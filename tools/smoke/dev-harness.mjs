#!/usr/bin/env node
/**
 * The developer harness panel (DH-M6, MC-960), end to end.
 *
 * Real index.html + static/js + static/css in Chromium, talking to the REAL
 * harness routes (tools/smoke/dev_harness_server.py): activation behind the
 * passcode, a real checker process, and a real managed merge-back on a
 * throwaway repository. It asserts:
 *   - the project menu opens the panel, its first line says what it is for;
 *   - an unconfigured project gets one next step and no errors;
 *   - set up to Enforce through the panel alone (guidance install, commands,
 *     passcode), by clicking;
 *   - a failing change is held from merging and a passing one merges, and the
 *     panel says which was which;
 *   - a slow answer for project A never paints over project B, and a slow
 *     answer from an earlier opening never paints over a later run;
 *   - keyboard open, operate and close; 1440 and 390 wide; light and dark.
 *
 * RUN  node tools/smoke/dev-harness.mjs [--shots]
 * --shots writes docs/screenshots/dev-harness-*.png. MC_PYTHON picks the
 * interpreter. Exit 0 = all pass; 1 = a regression.
 */
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const ORIGIN = 'http://mc.smoke.test';
const STATIC = loadStaticJsCss(REPO_ROOT);
const SHOTS = process.argv.includes('--shots');
const SHOT_DIR = resolve(REPO_ROOT, 'docs', 'screenshots');

let bad = 0;
const ok = (m) => console.log('  ✓ ' + m);
const fail = (m) => { console.error('  ✗ ' + m); bad++; };
const check = (label, good, got) => (good ? ok(label) : fail(`${label}${got === undefined ? '' : `: got ${JSON.stringify(got)}`}`));

function pythonPath() {
  if (process.env.MC_PYTHON) return process.env.MC_PYTHON;
  // A worktree has no .venv of its own: fall back to the main checkout's.
  for (const root of [REPO_ROOT, resolve(REPO_ROOT, '..', '..', '..')]) {
    for (const rel of ['.venv/Scripts/python.exe', '.venv/bin/python']) {
      const candidate = resolve(root, rel);
      if (existsSync(candidate)) return candidate;
    }
  }
  return 'python';
}

function startBackend() {
  const child = spawn(pythonPath(), [resolve(__dirname, 'dev_harness_server.py')], { cwd: REPO_ROOT });
  let stderr = '';
  child.stderr.on('data', (d) => { stderr = (stderr + d).slice(-6000); });
  return new Promise((done, broken) => {
    const lines = createInterface({ input: child.stdout });
    lines.once('line', (line) => done({ child, info: JSON.parse(line), errors: () => stderr }));
    child.once('exit', (code) => broken(new Error(`backend exited ${code}: ${stderr}`)));
  });
}

async function boot(browser, backend, { width = 1440, tone = 'warm' } = {}) {
  const base = `http://127.0.0.1:${backend.info.port}`;
  const context = await browser.newContext({ viewport: { width, height: width < 600 ? 844 : 900 } });
  await context.addInitScript((t) => localStorage.setItem('mc_tone', t), tone);
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => { if (!/cdn\.jsdelivr\.net/.test(String(e))) errors.push(String(e)); });
  const holds = []; // { test(url), promise }: delay matching answers until released
  const requests = [];
  const projects = backend.info.projects.map((p, i) => ({
    ...p, status: 'active', domain: 'general', emoji: '🧪', description: '', summary: '',
    current_task: 'Idle', next_action: '', blocked: false, blocked_reason: null, activity_log: [],
    backlog: [], last_updated: '2026-11-19T00:00:00Z', last_updated_relative: 'today',
    last_completed: null, live_agent: null, display_order: i, provider: 'claude',
    use_streaming_agent: true,
  }));
  await page.route('**/*', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
    if (STATIC[path]) return route.fulfill({ status: 200, contentType: STATIC[path][0], body: STATIC[path][1] });
    if (/\/dev-harness(\/|$)/.test(path) || path === '/api/skills/import/git') {
      requests.push(`${req.method()} ${path}`);
      // Fetched now, delivered when released: a late answer carries old state.
      const res = await fetch(base + path, {
        method: req.method(), body: req.method() === 'POST' ? req.postData() : undefined,
        headers: { 'Content-Type': 'application/json', Origin: 'http://localhost:5199' },
      });
      const body = await res.text();
      const hold = holds.find((h) => !h.used && h.test(path));
      if (hold) { hold.used = true; await hold.promise; }
      return route.fulfill({ status: res.status, contentType: 'application/json', body }).catch(() => {});
    }
    if (path === '/api/projects') return json(projects);
    if (path === '/api/local-auth/status') return json({ configured: true });
    if (path === '/api/characters') return json([]);
    if (path === '/api/config') return json({});
    if (path === '/api/floor') return json({});
    return route.abort();
  });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => typeof window.openDevHarnessPanel === 'function', null, { timeout: 15000 });
  await page.waitForFunction((n) => typeof allProjects !== 'undefined' && allProjects.length === n,
    projects.length, { timeout: 15000 }); // the Claydo button is hidden on phones
  const hold = (test) => {
    let release;
    const promise = new Promise((done) => { release = done; });
    holds.push({ test, promise, used: false });
    return release;
  };
  return { context, page, errors, requests, hold };
}

const nextStep = (page) => page.getAttribute('#dev-harness-overlay .dh-next', 'data-dh-next');
const waitStep = (page, code) => page.waitForSelector(`#dev-harness-overlay .dh-next[data-dh-next="${code}"]`, { timeout: 30000 });
const panelText = (page) => page.innerText('#dev-harness-overlay');

async function openFromMenu(page, pid) {
  await page.evaluate((id) => openProjectModal(id), pid);
  const modal = `#modal-layer .modal-window[data-modal-id="${pid}"]`;
  await page.waitForSelector(modal, { timeout: 5000 });
  await page.click(`${modal} .modal-menu-btn`);
  await page.locator(`#modal-menu-${pid} .modal-menu-item[data-pm-action="engineering"]`).click();
  await page.waitForSelector('#dev-harness-overlay.visible .dh-next', { timeout: 10000 });
}

async function openDirect(page, pid) {
  await page.evaluate((id) => window.openDevHarnessPanel(id), pid);
  await page.waitForSelector('#dev-harness-overlay.visible .dh-next', { timeout: 10000 });
}

async function section(page, id) {
  const details = page.locator(`#dev-harness-overlay details[data-dh-section="${id}"]`);
  if (!(await details.evaluate((el) => el.open))) await details.locator('summary').click();
}

async function passcode(page, value) {
  const input = page.locator('input[id^="hp-passcode-"]');
  await input.waitFor({ timeout: 10000 });
  await input.fill(value);
  await input.press('Enter');
}

async function activate(page, mode, secret) {
  await page.check(`#dh-mode-${mode}`);
  await page.click('#dh-activate');
  await page.waitForSelector('#dh-confirm', { timeout: 15000 });
  if (await page.locator('#dh-ack').count()) {
    if (!(await page.isDisabled('#dh-confirm-go'))) fail(`${mode}: Confirm is enabled before the losses are accepted`);
    await page.check('#dh-ack');
  }
  await page.click('#dh-confirm-go');
  await passcode(page, secret);
  await page.waitForFunction((m) => document.querySelector('#dev-harness-overlay .dh-message')?.textContent.includes(`Now in ${m}`), mode, { timeout: 30000 });
}

async function shot(page, name) {
  if (!SHOTS) return;
  mkdirSync(SHOT_DIR, { recursive: true });
  await page.waitForTimeout(250); // the overlay fades in
  await page.screenshot({ path: resolve(SHOT_DIR, `dev-harness-${name}.png`) });
}

/** The answer to "what do I give up" and the button that accepts it are on screen together. */
async function confirmFits(page, label) {
  const out = await page.evaluate(() => {
    const go = document.getElementById('dh-confirm-go').getBoundingClientRect();
    const ack = document.getElementById('dh-ack')?.getBoundingClientRect();
    return { h: innerHeight, goTop: go.top, goBottom: go.bottom, ackTop: ack ? ack.top : go.top };
  });
  check(`${label}: the losses checkbox and Confirm are both on screen`,
    out.ackTop >= 0 && out.goTop >= 0 && out.goBottom <= out.h, out);
}

/** Nothing may be cut off sideways, and the panel stays inside the screen. */
async function fits(page, label) {
  const out = await page.evaluate(() => {
    const dialog = document.querySelector('#dev-harness-overlay .dh-dialog');
    const scroll = dialog.querySelector('.dh-scroll');
    const box = dialog.getBoundingClientRect();
    return { w: innerWidth, h: innerHeight, left: box.left, right: box.right, top: box.top,
      bottom: box.bottom, spill: scroll.scrollWidth - scroll.clientWidth,
      foot: dialog.querySelector('.dh-foot').getBoundingClientRect().bottom };
  });
  check(`${label}: panel inside the screen, nothing cut off sideways`,
    out.left >= 0 && out.right <= out.w + 0.5 && out.top >= 0 && out.bottom <= out.h + 0.5
      && out.spill <= 1 && out.foot <= out.h + 0.5, out);
}

async function land(backend, change) {
  const res = await fetch(`http://127.0.0.1:${backend.info.port}/_fixture/land`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ project_id: 'harness-a', change }),
  });
  return res.json();
}

async function setUp(page, backend) {
  const secret = backend.info.passcode;
  console.log('\n[set up: an unconfigured project, through the panel]');
  await openFromMenu(page, 'harness-a');
  const intro = await page.innerText('#dev-harness-overlay .dh-intro');
  check('the first line says what it is for and what turning it on changes',
    /checks what agents change/.test(intro) && /nothing is blocked/.test(intro) && /held/.test(intro), intro);
  check('one next step for an unconfigured project', await nextStep(page) === 'start'
    && await page.locator('#dev-harness-overlay .dh-next').count() === 1, await nextStep(page));
  check('no error on screen before anything is set up', await page.locator('#dev-harness-overlay .dh-error').count() === 0);
  check('Preview is the preselected mode', await page.isChecked('#dh-mode-preview'));
  await shot(page, 'first-open-1440');

  await page.click('#dh-activate');
  await page.waitForSelector('#dh-confirm', { timeout: 15000 });
  if (await page.locator('#dh-ack').count()) await page.check('#dh-ack');
  await page.click('#dh-confirm-go');
  await passcode(page, 'wrong-passcode');
  await page.waitForFunction(() => /Wrong dashboard passcode/.test(document.body.innerText), null, { timeout: 10000 });
  ok('a wrong passcode is refused');
  await passcode(page, secret);
  await page.waitForFunction(() => document.querySelector('#dev-harness-overlay .dh-message')?.textContent.includes('Now in preview'), null, { timeout: 30000 });
  ok('Preview activated with the passcode');

  await waitStep(page, 'guidance');
  await section(page, 'guidance');
  await page.click('#dh-fetch');
  await passcode(page, secret);
  await page.waitForSelector('#dh-install', { timeout: 15000 });
  check('the install plan says where it writes', /\.clayrune/.test(await panelText(page)));
  await page.click('#dh-install');
  await passcode(page, secret);
  await page.waitForFunction(() => /install is running/.test(document.querySelector('#dev-harness-overlay .dh-message')?.textContent || ''), null, { timeout: 15000 });
  await page.waitForTimeout(1500);
  await page.click('#dh-refresh');

  await waitStep(page, 'narrow');
  await section(page, 'setup');
  await page.click('#dh-relax');
  await waitStep(page, 'commands');
  await section(page, 'commands');
  await page.fill('#dh-commands', 'not json');
  await page.click('#dh-activate');
  await page.waitForSelector('#dev-harness-overlay .dh-error', { timeout: 10000 });
  check('unreadable commands get a plain sentence', /must be JSON/.test(await panelText(page)));
  const refused = JSON.parse(backend.info.commands['harness-a']);
  refused.steps[0].targets = ['tests'];
  await page.fill('#dh-commands', JSON.stringify(refused));
  await page.click('#dh-activate');
  await page.waitForFunction(() => /check commands were refused/.test(document.querySelector('#dev-harness-overlay .dh-message')?.textContent || ''), null, { timeout: 15000 });
  check('commands the server refuses are explained in a sentence', !/invalid_/.test(await panelText(page)));
  await page.fill('#dh-commands', backend.info.commands['harness-a']);
  await section(page, 'setup');
  const cap = page.locator('#dev-harness-overlay input[data-dh="cap"]').first();
  await cap.fill('480');
  check('typing a measured cap keeps the cursor in the field',
    await cap.evaluate((el) => el === document.activeElement));
  await page.check('#dh-mode-preview');
  await page.click('#dh-activate');
  await page.waitForSelector('#dh-confirm', { timeout: 15000 });
  check('the confirmation lists the commands that may run', /checker\.py/.test(await page.innerText('#dh-confirm')));
  await confirmFits(page, '1440');
  // The fixture's real command line names this machine's folders; keep it out of the picture.
  await page.locator('#dh-confirm code').evaluateAll((els) => els.forEach((el) => { el.textContent = 'python .clayrune/checker.py tests'; }));
  await shot(page, 'confirm-1440');
  await page.check('#dh-ack');
  await page.click('#dh-confirm-go');
  await passcode(page, secret);
  await waitStep(page, 'measure');
  ok('commands approved; next step is one check run');

  await section(page, 'runs');
  await page.click('#dh-run');
  await page.waitForSelector('#dh-run[disabled]', { timeout: 5000 });
  check('a running check disables the run button', true);
  await waitStep(page, 'ready');
  check('the passing run counts for Enforce', /counts for Enforce/.test(await panelText(page)));
  await activate(page, 'enforce', secret);
  await waitStep(page, 'on');
  ok('Enforce activated through the panel');
}

async function holdsAndPasses(page, backend) {
  console.log('\n[two agent changes: one held, one merged]');
  const held = await land(backend, 'bad');
  check('the failing change is held and master is untouched',
    held.status === 'awaiting_standards' && held.master === 'value = 1\n', held);
  const merged = await land(backend, 'good');
  check('the passing change merges', merged.status === 'clean' && merged.master === 'value = 2\n', merged);
  await openDirect(page, 'harness-a');
  await section(page, 'runs');
  const rows = await page.locator('#dev-harness-overlay .dh-run').allInnerTexts();
  check('the panel shows the held run as held', rows.some((r) => /Failed/.test(r) && /Held from merging/.test(r)), rows);
  check('the panel shows the passing merge', rows.some((r) => /Passed/.test(r) && /Not held/.test(r)), rows);
  await page.locator('#dev-harness-overlay .dh-runs').scrollIntoViewIfNeeded();
  await shot(page, 'results-1440');
}

async function staleAnswers(page, hold, backend) {
  console.log('\n[late answers]');
  let release = hold((p) => p === '/api/project/harness-a/dev-harness/overview');
  await page.evaluate(() => window.openDevHarnessPanel('harness-a'));
  await openDirect(page, 'harness-b');
  release();
  await page.waitForTimeout(800);
  const head = await page.innerText('#dh-heading');
  check('a slow answer for project A does not paint over project B',
    /harness-b/.test(head) && await nextStep(page) === 'start', { head, step: await nextStep(page) });

  // Same project, two openings, each with a run: the first one's late answer is dropped.
  await openDirect(page, 'harness-a');
  await section(page, 'runs');
  const firstRuns = await page.locator('#dev-harness-overlay .dh-run').count();
  release = hold((p) => p === '/api/project/harness-a/dev-harness/preview');
  await page.click('#dh-run');
  await page.waitForTimeout(2500); // the run finishes; its "started" answer is still held
  await page.click('#dh-close');
  await openDirect(page, 'harness-a');
  await section(page, 'runs');
  await page.click('#dh-run');
  await page.waitForFunction(() => /run passed|did not pass/.test(document.querySelector('#dev-harness-overlay .dh-message')?.textContent || ''), null, { timeout: 30000 });
  const before = await panelText(page);
  release();
  await page.waitForTimeout(800);
  check('a slow answer from an earlier run does not paint over a later one', await panelText(page) === before);
  check('both runs are listed', await page.locator('#dev-harness-overlay .dh-run').count() === firstRuns + 2);
  await page.click('#dh-close');
}

async function nextStepElsewhere(page) {
  console.log('\n[nothing to work with yet]');
  await openDirect(page, 'harness-empty');
  check('a project with no code folder gets that one step', await nextStep(page) === 'folder'
    && await page.locator('#dev-harness-overlay .dh-error').count() === 0, await nextStep(page));
  await page.click('#dh-close');
}

async function keyboard(page) {
  console.log('\n[keyboard]');
  await openFromMenu(page, 'harness-b');
  check('focus moves into the panel', await page.evaluate(() => !!document.activeElement.closest('#dev-harness-overlay')));
  let inside = true;
  for (let i = 0; i < 40; i++) {
    await page.keyboard.press('Tab');
    inside = inside && await page.evaluate(() => !!document.activeElement.closest('#dev-harness-overlay'));
  }
  check('Tab stays inside the panel', inside);
  await page.focus('#dh-sum-tools');
  await page.keyboard.press('Enter');
  check('a section opens from the keyboard and keeps focus', await page.evaluate(() =>
    document.querySelector('#dev-harness-overlay [data-dh-section="tools"]').open && document.activeElement.id === 'dh-sum-tools'));
  await page.focus('#dh-mode-preview');
  await page.keyboard.press('ArrowRight');
  check('the mode changes with arrow keys and keeps focus', await page.evaluate(() =>
    document.activeElement.id === 'dh-mode-enforce' && document.activeElement.checked));
  await page.keyboard.press('Escape');
  check('Escape closes it', !(await page.evaluate(() => document.getElementById('dev-harness-overlay').classList.contains('visible'))));
}

async function looks(browser, backend) {
  console.log('\n[widths and themes]');
  for (const [width, tone] of [[1440, 'dark'], [390, 'warm'], [390, 'dark']]) {
    const { context, page, errors } = await boot(browser, backend, { width, tone });
    const name = `${width}${tone === 'dark' ? '-dark' : ''}`;
    await openDirect(page, 'harness-a');
    await section(page, 'runs');
    await page.locator('#dev-harness-overlay .dh-runs').scrollIntoViewIfNeeded();
    await fits(page, name);
    await shot(page, `results-${name}`);
    await openDirect(page, 'harness-b');
    await fits(page, `${name} first open`);
    await shot(page, `first-open-${name}`);
    await page.click('#dh-activate');
    await page.waitForSelector('#dh-confirm', { timeout: 15000 });
    await confirmFits(page, name);
    await fits(page, `${name} confirm`);
    if (width < 600) await shot(page, `confirm-${name}`);
    check(`${name}: no page errors`, errors.length === 0, errors);
    await context.close();
  }
}

let backend;
let browser;
try {
  backend = await startBackend();
  browser = await chromium.launch();
  const main = await boot(browser, backend);
  await setUp(main.page, backend);
  await holdsAndPasses(main.page, backend);
  await staleAnswers(main.page, main.hold, backend);
  await nextStepElsewhere(main.page);
  await keyboard(main.page);
  check('1440 light: no page errors', main.errors.length === 0, main.errors);
  await main.context.close();
  await looks(browser, backend);
} catch (e) {
  fail('harness error: ' + e.stack);
  if (backend) console.error(backend.errors());
} finally {
  if (browser) await browser.close();
  if (backend) {
    backend.child.stdin.end();
    await new Promise((done) => { backend.child.once('exit', done); setTimeout(done, 15000); });
  }
}
console.log(bad ? `\n${bad} FAILED` : '\nall passed');
process.exit(bad ? 1 : 0);
