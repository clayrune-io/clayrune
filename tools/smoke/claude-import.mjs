#!/usr/bin/env node
/**
 * Bring in projects from Claude Code and Codex.
 *
 * Covers, at 1440 and 390 wide:
 *   A. First-run wizard: the 'import' step appears after "Protect your work",
 *      lists newest first, pre-ticks up to 5 with repeat use, the Add button
 *      counts the ticks, Add POSTs /api/project/<id> once per ticked project
 *      (the add-project endpoint, same body shape as the Create Project form),
 *      a refused project is reported by name with the server's reason and stays
 *      in the list, added ones leave the list, and the card never scrolls
 *      sideways.
 *   B. Nothing to import  -> the step is left out of the wizard.
 *   C. Failed histories are named while available projects can still be added.
 *   D. Create Project form -> "Bring in your existing projects" opens the same
 *      importer as a content-sized modal with a resizable, scrolling list.
 *
 * Hermetic like first-run-setup-gate.mjs: route-mocked /api/*, real index.html
 * and static/js/*.js, no running server.
 *
 * RUN   cd tools/smoke && node claude-import.mjs
 * Exit 0 = every assertion holds; 1 = a regression or a page error fired.
 * Screenshots land in _scratch/smoke-screens/screenshots (SHOTS=0 to skip).
 */
import { readFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { screensDir } from './_screens.mjs';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const SHOT_DIR = screensDir(REPO_ROOT, 'docs/screenshots');
const SHOTS = process.env.SHOTS !== '0';
if (SHOTS) mkdirSync(SHOT_DIR, { recursive: true });
const ORIGIN = 'http://mc.smoke.test';
const STATIC = loadStaticJsCss(REPO_ROOT);

const CLAYRUNE_PROJECT = {
  id: 'clayrune', name: 'Clayrune', status: 'active', domain: 'general',
  _is_onboarding_project: true, emoji: '', description: '', summary: 'tour',
  current_task: 'Tour Clayrune', next_action: '', blocked: false, blocked_reason: null,
  activity_log: [], backlog: [], project_path: '/smoke/clayrune',
  last_updated: '2026-09-14T00:00:00Z', last_updated_relative: 'today',
  last_completed: null, live_agent: null, display_order: 0, provider: 'claude',
  use_streaming_agent: true, roster: [],
};
const CODEX_SIGNED_IN = {
  providers: [
    { name: 'codex', display_name: 'Codex', installed: true, in_use: true, default: true, auth_status: 'ok' },
    { name: 'claude', display_name: 'Claude Code', installed: true, in_use: false, default: false, auth_status: 'not_logged_in' },
  ],
  default: 'codex',
};

const NAMES = ['mission-control', 'clayrune-cloud', 'dotfiles', 'resume-site', 'trading-bot', 'my_notes', 'old-experiment', 'a-very-long-project-folder-name-that-keeps-going'];
const NOW = Date.now();
const CANDIDATES = NAMES.map((name, i) => ({
  path: `/home/smoke/work/${name}`, name, id: name.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, ''),
  last_activity: new Date(NOW - (i + 1) * 86400 * 1000 * (i + 1)).toISOString().replace(/\.\d+Z$/, 'Z'),
  session_count: i === 1 ? 1 : 12 - i,
  sources: i === 0 ? ['claude', 'codex'] : i === 3 ? ['codex'] : ['claude'],
}));
const SCAN_OK = { ok: true, candidates: CANDIDATES, total: CANDIDATES.length, truncated: false,
  skipped: { missing: 3, registered: 1, worktree: 2, install_dir: 0, home_or_root: 1, no_cwd: 0,
    clayrune_data: 1, temp: 2, claude_working: 1, system_dir: 1, codex_empty_chat: 19 } };
const EMPTY = { ...SCAN_OK, candidates: [], total: 0, skipped: {} };
const SINGLE = { ...SCAN_OK, candidates: [CANDIDATES[1]], total: 1 };
const MANY = { ...SCAN_OK, total: 25, candidates: Array.from({ length: 25 }, (_, i) => ({
  ...CANDIDATES[i % CANDIDATES.length], id: `folder_${i + 1}`, name: `Folder ${i + 1}`,
  path: `/home/smoke/work/folder_${i + 1}`, session_count: 1,
})) };

const ok = (m) => console.log('  ✓ ' + m);
let bad = 0;
const fail = (m) => { console.error('  ✗ ' + m); bad++; };
const check = (cond, good, badMsg) => (cond ? ok(good) : fail(badMsg));

let browser;
let n = 0;

async function scenario(name, { width, scan, refuse = {}, setupDone = false, holdScan = false }, run) {
  n++;
  console.log(`\n[${n}] ${name} @${width}`);
  const ctx = await browser.newContext({ viewport: { width, height: width < 600 ? 800 : 900 }, isMobile: width < 600, hasTouch: width < 600 });
  const page = await ctx.newPage();
  page.setDefaultTimeout(6000);
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  const created = [];
  let releaseScan;
  const scanReady = new Promise(resolve => { releaseScan = resolve; });
  if (!holdScan) releaseScan();
  const config = { setup_completed: setupDone, default_provider: 'codex', agent_model: 'tier:balanced' };
  const json = (route, body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

  await page.route('**/*', (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
    const hit = STATIC[path];
    if (hit) return route.fulfill({ status: 200, contentType: hit[0], body: hit[1] });
    if (path === '/api/projects') return json(route, [CLAYRUNE_PROJECT]);
    if (path === '/api/config') return json(route, req.method() === 'PUT' ? {} : config);
    if (path === '/api/setup/complete') return json(route, { ok: true, setup_completed: true });
    if (path === '/api/update-ping/choice') return json(route, { ok: true });   // setup's update-check step awaits this save
    if (path === '/api/local-auth/status') return json(route, { configured: true });
    if (path === '/api/claude-import/scan') {
      return scanReady.then(() => scan === 'fail'
        ? json(route, { ok: false, error: 'disk on fire' }, 500)
        : json(route, scan, scan.ok ? 200 : 500));
    }
    const m = path.match(/^\/api\/project\/([^/]+)$/);
    if (m && req.method() === 'POST') {
      const body = JSON.parse(req.postData() || '{}');
      created.push({ id: decodeURIComponent(m[1]), body });
      check(!('passcode' in body), 'import sends no passcode', 'unexpected proof in import body');
      if (refuse[body.project_path]) return json(route, { error: refuse[body.project_path] }, 409);
      return json(route, { ok: true, id: decodeURIComponent(m[1]) });
    }
    if (path === '/api/characters') return json(route, []);
    if (path === '/api/agent/providers') return json(route, CODEX_SIGNED_IN);
    if (path === '/api/system/update/status') return json(route, { is_git_repo: true, behind: 0, ahead: 0, has_local_changes: false, update_available: false, projects_in_install_dir: [] });
    return route.abort();
  });

  try {
    await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
    await run(page, created, releaseScan);
  } finally {
    releaseScan();
    if (pageErrors.length) fail(`[${name}] uncaught exception(s): ${pageErrors.join(' | ')}`);
    await ctx.close();
  }
}

const title = (page) => page.evaluate(() => (document.querySelector('#setup-overlay .wt-title') || {}).textContent || null);
const shot = async (page, file) => { if (SHOTS) await page.screenshot({ path: resolve(SHOT_DIR, file) }); };

// Welcome -> Make it yours -> phone -> detail -> protect -> (import | tour).
async function walkToAfterProtect(page) {
  await page.waitForSelector('#setup-overlay .wt-title', { timeout: 5000 });
  await page.click('#setup-overlay .wt-btn-primary');                       // Get started (connections skipped)
  await page.waitForFunction(() => document.querySelector('#setup-overlay .wt-title')?.textContent === 'Help count Clayrune installs');
  await page.click('#setup-overlay .wt-btn-primary');                       // -> Make it yours
  await page.waitForFunction(() => document.querySelector('#setup-overlay .wt-title')?.textContent === 'Make it yours');
  await page.click('#setup-overlay .wt-btn-primary');                       // -> phone
  await page.waitForFunction(() => document.querySelector('#setup-overlay .wt-title')?.textContent === 'Use Clayrune from your phone?');
  await page.click('#setup-overlay button:has-text("Not now")');            // -> detail
  await page.waitForFunction(() => document.querySelector('#setup-overlay .wt-title')?.textContent === 'How much detail do you want to see?');
  await page.click('#setup-overlay .wt-btn-primary');                       // -> protect
  await page.waitForFunction(() => document.querySelector('#setup-overlay .wt-title')?.textContent === 'Protect your work');
  await page.click('#setup-overlay .wt-btn-primary');                       // -> next
  await page.waitForTimeout(200);
}

const rows = (page) => page.evaluate(() => Array.from(document.querySelectorAll('#claude-import-root .ci-row')).map(r => ({
  name: r.querySelector('.ci-name').textContent, on: r.querySelector('input').checked,
  sources: r.querySelector('.ci-sources').textContent })));
const modalRows = (page) => page.evaluate(() => Array.from(document.querySelectorAll('[data-modal-id="__claude_import"] .ci-row')).map(r => ({
  name: r.querySelector('.ci-name').textContent, on: r.querySelector('input').checked,
  sources: r.querySelector('.ci-sources').textContent })));
const addLabel = (page) => page.evaluate(() => (document.querySelector('#claude-import-root .ci-actions button') || {}).textContent || null);
const overflowX = (page, sel) => page.evaluate((s) => { const e = document.querySelector(s); return e ? e.scrollWidth - e.clientWidth : -1; }, sel);
const MODAL = '[data-modal-id="__claude_import"]';

async function openImporter(page) {
  await page.waitForFunction(() => typeof window.openNewProjectForm === 'function');
  await page.evaluate(() => window.openNewProjectForm());
  await page.click('[data-modal-id="__new_project"] a:has-text("Bring in your existing projects")');
}

const dialogGeometry = (page) => page.locator(`${MODAL} .ci-dialog`).evaluate(dialog => {
  const panel = dialog.getBoundingClientRect();
  const rect = selector => dialog.querySelector(selector)?.getBoundingClientRect();
  return {
    y: panel.top, bottom: panel.bottom, height: panel.height,
    maxHeight: parseFloat(getComputedStyle(dialog).maxHeight), viewport: innerHeight,
    bottomGap: panel.bottom - rect('.ci-note').bottom,
    widthGap: dialog.clientWidth - rect('.ci-modal-body').width,
    listHeight: rect('.ci-list')?.height || 0,
    addBottom: rect('.ci-actions button')?.bottom,
    listScroll: dialog.querySelector('.ci-list')?.scrollHeight || 0,
  };
});

function checkDialogFit(state, g, width) {
  const expectedGap = width === 390 ? 20 : 24;
  check(Math.abs(g.bottomGap - expectedGap) <= 2 && Math.abs(g.widthGap) <= 1
    && g.bottom <= g.viewport + 1 && g.y >= -1
    && g.height <= g.maxHeight + 1 && (!g.addBottom || g.addBottom < g.bottom),
  `${state}: body fills width and only the ${expectedGap}px padding sits below the note`,
  `${state}: dialog geometry ${JSON.stringify(g)}`);
}

async function dragSouth(page, delta) {
  const handle = await page.locator(`${MODAL} .mc-resize-s`).boundingBox();
  const x = handle.x + handle.width / 2;
  const y = handle.y + handle.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  try {
    await page.mouse.move(x, y + delta, { steps: 5 });
  } finally {
    await page.mouse.up();
  }
}

try {
  browser = await chromium.launch();

  for (const width of [1440, 390]) {
    const tag = width === 1440 ? 'desktop' : 'phone';

    await scenario('wizard: import step lists, ticks 5, adds through /api/project/<id>', { width, scan: SCAN_OK,
      refuse: { '/home/smoke/work/dotfiles': 'Path already used by project "Dots". Each project needs its own folder.' } }, async (page, created) => {
      await walkToAfterProtect(page);
      check(await title(page) === 'Bring in your existing projects', 'import step follows "Protect your work"', `expected import step, got: ${await title(page)}`);
      const progress = await page.evaluate(() => document.querySelector('#setup-overlay .setup-band-progress').textContent);
      ok(`progress band reads: ${progress}`);
      await page.waitForSelector('#claude-import-root .ci-row');
      const r = await rows(page);
      check(r.length === 8 && r.map(x => x.name).join() === NAMES.join(), 'all 8 rows, in the order the server returned (newest first)', `rows: ${r.map(x => x.name)}`);
      check(r[0]?.sources === 'Claude Code · Codex' && r[1]?.sources === 'Claude Code' && r[3]?.sources === 'Codex',
        'labels show Claude Code, Codex, or both on one row', `source labels: ${r.map(x => x.sources)}`);
      const note = await page.locator('#claude-import-root .ci-note').textContent();
      check(note.includes('~/.claude') && note.includes('~/.codex'), 'read-only note names both histories', `note: ${note}`);
      check(r.filter(x => x.on).map(x => x.name).join() === [0, 2, 3, 4, 5].map(i => NAMES[i]).join(),
        'ticks the five most recent folders with repeat use', `ticked: ${r.filter(x => x.on).map(x => x.name)}`);
      check(await addLabel(page) === 'Add 5 projects', 'button reads "Add 5 projects"', `button: ${await addLabel(page)}`);
      const skipped = await page.evaluate(() => (document.querySelector('#claude-import-root .ci-skipped') || {}).textContent || '');
      check(['3 folders that no longer exist', '2 Clayrune agent worktrees', '1 Clayrune data folder',
        '2 temporary folders', '1 Claude app working folder', '1 Windows system folder',
        '19 empty Codex chat folders'].every(label => skipped.includes(label)),
      'names the skipped folders and counts', `skipped line: ${skipped}`);
      await shot(page, `claude-import-wizard-${tag}-${width}.png`);

      // Swap a repeat-use folder for a one-session folder.
      await page.click('#claude-import-root .ci-row:nth-child(6) input');
      check(await addLabel(page) === 'Add 4 projects', 'unticking one updates the count', `button: ${await addLabel(page)}`);
      await page.click('#claude-import-root .ci-row:nth-child(2) input');
      check(await addLabel(page) === 'Add 5 projects', 'ticking another updates the count', `button: ${await addLabel(page)}`);

      check(await overflowX(page, '#setup-overlay .wt-card') <= 1, `card does not scroll sideways at ${width}`, `card overflowX=${await overflowX(page, '#setup-overlay .wt-card')}`);

      await page.click('#claude-import-root .ci-actions button');
      await page.waitForSelector('#claude-import-root .ci-results');
      check(await page.locator('[data-modal-id^="__human-proof-"]').count() === 0,
        'wizard imports without a passcode prompt', 'wizard import prompted for proof');
      check(created.length === 5, 'one POST per ticked project', `POSTs: ${created.map(c => c.id)}`);
      const want = ['mission_control', 'clayrune_cloud', 'dotfiles', 'resume_site', 'trading_bot'];
      check(created.map(c => c.id).join() === want.join(), 'POSTs go to /api/project/<suggested id>', `ids: ${created.map(c => c.id)}`);
      const b = created.find(c => c.id === 'mission_control').body;
      check(b.name === 'mission-control' && b.project_path === '/home/smoke/work/mission-control' && b.domain === 'general' && b.status === 'active',
        'body has name, project_path, domain, status (the Create Project shape)', `body: ${JSON.stringify(b)}`);
      const codexOnly = created.find(c => c.id === 'resume_site');
      check(codexOnly && !('provider' in codexOnly.body), 'Codex-only project inherits the configured engine with Claude signed out',
        `Codex-only create: ${JSON.stringify(codexOnly)}`);
      const res = await page.evaluate(() => document.querySelector('#claude-import-root .ci-results').textContent);
      check(/Added 4 projects: mission-control, clayrune-cloud, resume-site, trading-bot/.test(res), 'reports what was added', `results: ${res}`);
      check(/dotfiles not added: Path already used by project "Dots"/.test(res), 'reports the refused project with the server reason', `results: ${res}`);
      const after = await rows(page);
      check(after.map(x => x.name).join() === ['dotfiles', 'my_notes', 'old-experiment', 'a-very-long-project-folder-name-that-keeps-going'].join(),
        'added projects left the list; the refused one stayed', `rows after: ${after.map(x => x.name)}`);
      await shot(page, `claude-import-wizard-${tag}-${width}-added.png`);

      await page.click('#setup-overlay .wt-btn-primary');                   // Next
      await page.waitForFunction(() => document.querySelector('#setup-overlay .wt-title')?.textContent === 'Take the tour?');
      ok('Next continues to the tour offer');
    });

    await scenario('wizard: nothing to import -> step left out', { width,
      scan: { ok: true, candidates: [], total: 0, truncated: false, skipped: { missing: 0, registered: 0, worktree: 0, install_dir: 0, home_or_root: 0, no_cwd: 0 } } }, async (page) => {
      await walkToAfterProtect(page);
      check(await title(page) === 'Take the tour?', 'goes straight to the tour offer', `title: ${await title(page)}`);
    });

    await scenario('wizard: scan endpoint unavailable -> step left out', { width, scan: 'fail' }, async (page) => {
      await walkToAfterProtect(page);
      check(await title(page) === 'Take the tour?', 'goes straight to the tour offer', `title: ${await title(page)}`);
    });

    if (width === 390) {
      await scenario('wizard: both history scans fail', {
        width, scan: { ok: false, errors: { claude: 'denied', codex: 'denied' } },
      }, async (page) => {
        await walkToAfterProtect(page);
        const warning = await page.locator('#claude-import-root .ci-scan-warning').textContent();
        check(warning === 'Could not read Claude Code or Codex history.', 'names both failed histories', `warning: ${warning}`);
        await page.click('#setup-overlay .wt-btn-primary');
        await page.waitForFunction(() => document.querySelector('#setup-overlay .wt-title')?.textContent === 'Take the tour?');
        ok('can continue to the tour after both failures');
      });
    }

    const failed = width === 390 ? 'claude' : 'codex';
    const good = failed === 'claude' ? CANDIDATES[3] : CANDIDATES[1];
    const label = failed === 'claude' ? 'Claude Code' : 'Codex';
    await scenario(`wizard: ${label} scan fails and the other project can be added`, {
      width, scan: { ...SCAN_OK, candidates: [good], total: 1, errors: { [failed]: 'denied' } },
    }, async (page, created) => {
      await walkToAfterProtect(page);
      const warning = await page.locator('#claude-import-root .ci-scan-warning').textContent();
      check(warning === `Could not read ${label} history.`, 'names the failed history', `warning: ${warning}`);
      check((await rows(page))[0]?.name === good.name, 'the other history is still listed', 'available project is missing');
      await page.click('#claude-import-root .ci-actions button');
      await page.waitForSelector('#claude-import-root .ci-results');
      check(created[0]?.id === good.id, 'can add from the other history', `POSTs: ${created.map(c => c.id)}`);
    });

    await scenario('Create Project form links to the importer modal', { width, scan: SCAN_OK, setupDone: true }, async (page, created) => {
      await openImporter(page);
      await page.waitForSelector('[data-modal-id="__claude_import"] .ci-row');
      check(await page.evaluate(() => !document.querySelector('[data-modal-id="__new_project"]')), 'the Create Project form closed', 'Create Project form still open');
      const r = await modalRows(page);
      check(r.length === 8 && r.filter(x => x.on).length === 5, 'modal lists 8, 5 ticked', `rows: ${JSON.stringify(r)}`);
      check(r[0]?.sources === 'Claude Code · Codex' && r[3]?.sources === 'Codex', 'modal labels both sources', `rows: ${JSON.stringify(r)}`);
      check(await overflowX(page, '[data-modal-id="__claude_import"] .modal-content') <= 1, `modal does not scroll sideways at ${width}`, 'modal overflows sideways');
      await shot(page, `claude-import-modal-${tag}-${width}.png`);
      await page.click('[data-modal-id="__claude_import"] .ci-actions button');
      await page.waitForSelector('[data-modal-id="__claude_import"] .ci-results');
      check(await page.locator('[data-modal-id^="__human-proof-"]').count() === 0,
        'standalone imports without a passcode prompt', 'standalone import prompted for proof');
      check(created.length === 5, 'modal Add creates the 5 ticked projects through the same endpoint', `POSTs: ${created.length}`);
    });

    for (const [state, scan, text] of [
      ['empty', EMPTY, 'No projects to bring in.'],
      ['error', 'fail', 'Could not scan project history'],
      ['one row', SINGLE, CANDIDATES[1].name],
      ['25 rows', MANY, MANY.candidates[0].name],
    ]) {
      await scenario(`modal fits ${state}`, { width, scan, setupDone: true, holdScan: true }, async (page, _created, releaseScan) => {
        await openImporter(page);
        await page.getByText('Looking through your Claude Code and Codex history', { exact: false }).waitFor();
        const loading = await dialogGeometry(page);
        checkDialogFit('loading', loading, width);
        releaseScan();
        await page.locator(MODAL).getByText(text, { exact: false }).first().waitFor();
        const loaded = await dialogGeometry(page);
        checkDialogFit(state, loaded, width);
        if (width === 1440 && state === '25 rows') {
          check(loaded.y < loading.y && Math.abs(loaded.y - (loaded.viewport - loaded.height) / 2) <= 2,
            'the taller dialog is centered after loading', `loading y=${loading.y}; loaded geometry ${JSON.stringify(loaded)}`);
        }
        if (state === 'one row') {
          check((await modalRows(page))[0]?.on, 'a single one-session folder is preselected', 'single-session fallback did not tick the row');
        }
        if (state !== '25 rows') return;

        const r = await modalRows(page);
        check(r.length === 25 && r.every((row, i) => row.on === (i < 5)),
          'if every folder has one session, ticks the first five', `ticked: ${r.filter(row => row.on).map(row => row.name)}`);
        const list = page.locator(`${MODAL} .ci-list`);
        const scrolled = await list.evaluate(el => { el.scrollTop = el.scrollHeight; return el.scrollTop; });
        check(scrolled > 0 && (await dialogGeometry(page)).bottomGap === loaded.bottomGap,
          'only the list scrolls, leaving Add and the note visible', `list scrollTop ${scrolled}`);
        await list.evaluate(el => { el.scrollTop = 0; });
        await shot(page, `mc1319-modal-${tag}-${width}.png`);
        if (width !== 1440) return;
        await dragSouth(page, -160);
        const smaller = await dialogGeometry(page);
        await dragSouth(page, 100);
        const taller = await dialogGeometry(page);
        check(smaller.height < loaded.height - 120 && taller.height >= smaller.height + 90
          && Math.abs((taller.listHeight - smaller.listHeight) - (taller.height - smaller.height)) <= 2
          && taller.listScroll > taller.listHeight,
        'dragging taller gives the added height to the scrolling list',
        `before drag: ${JSON.stringify(loaded)}; smaller: ${JSON.stringify(smaller)}; taller: ${JSON.stringify(taller)}`);
        checkDialogFit('after drag-resize', taller, width);
      });
    }
  }
} finally {
  if (browser) await browser.close();
}
console.log(bad ? `\n${bad} assertion(s) failed` : '\nall assertions passed');
process.exit(bad ? 1 : 0);
