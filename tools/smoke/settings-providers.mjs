#!/usr/bin/env node
/**
 * Settings -> Providers: every vendor is ONE row component, with the full
 * action set (F1 + the "unify all vendor UIs" scope addition, 2026-09-18).
 *
 * WHY THIS EXISTS
 * ----------------
 * Vendor setup used to live only in the first-run tour: once the default
 * vendor was installed and signed in, the tour step was skipped and Settings
 * could not install, sign in or switch to another vendor. Settings also
 * special-cased Claude (its own buttons + status line) so no two vendors
 * looked alike. Both surfaces now render rows through
 * provider-auth.js _renderProviderRow.
 *
 * Pins, at desktop AND 390px:
 *   1. Settings -> Providers lists every provider, incl. an uninstalled one.
 *   2. Every row has the same skeleton (head/name/state pill), every installed
 *      row the same action set (Default, Sign in, Check status), and the
 *      Claude row is byte-identical to another vendor in the same state once
 *      name/label are normalised — the per-vendor difference is only what a
 *      button DOES.
 *   3. ONE "Sign in" button per installed row (no separate "Sign in
 *      remotely" — Ron, 2026-09-22: two buttons that both mean "sign me in"
 *      collapse to one; auth-login-remote decides internally whether to use
 *      URL-capture, a PTY pop-out, or the host-window fallback).
 *   4. The buttons are wired: Install -> install-launch, Install selected ->
 *      the batch route (ONE request), Set default -> PUT default_provider,
 *      Check status -> that vendor's auth-probe, Check setup status ->
 *      /api/agent/providers?refresh=1.
 *   5. No horizontal overflow; every button sits inside the viewport.
 *   6. The tour step renders the SAME row shape and pre-ticks vendors that
 *      are already installed and signed in.
 *
 * Hermetic like settings-update-row.mjs: page + static assets served from
 * THIS checkout, /api/* canned, everything else aborted.
 *
 * RUN: node tools/smoke/settings-providers.mjs
 */
import { readFileSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve, join, normalize } from 'node:path';
import { chromium } from 'playwright';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const STATIC_ROOT = resolve(REPO_ROOT, 'static');
const ORIGIN = 'http://mc.smoke.test';

const ok = (m) => console.log('  ✓ ' + m);
let bad = 0;
const fail = (m) => { console.error('  ✗ ' + m); bad++; };
const check = (cond, good, badMsg) => (cond ? ok(good) : fail(badMsg));

const providers = [
  { name: 'claude', display_name: 'Claude Code', installed: true, version: '2.1.0', auth_status: 'ok',
    remote_login: true, install_hint: '', capabilities: {}, default: true, in_use: true },
  { name: 'codex', display_name: 'Codex CLI', installed: true, version: '2.1.0', auth_status: 'ok', key_saved: false,
    remote_login: true, install_hint: '', capabilities: {}, default: false, in_use: false },
  { name: 'gemini', display_name: 'Gemini CLI', installed: true, version: '0.9.0', auth_status: 'not_logged_in', key_saved: true,
    remote_login: false, install_hint: '', capabilities: { auth_probe_spends_quota: true }, default: false, in_use: false,
    cli_update: { status: 'update_failed', text: 'Auto-update failed (2026-10-02): npm EACCES' } },
  { name: 'qwen', display_name: 'Qwen Code', installed: false, version: null, auth_status: 'unknown',
    remote_login: false, install_hint: 'npm install -g @qwen-code/qwen-code', capabilities: {}, default: false, in_use: false },
];
let config = { default_provider: 'claude' };
const calls = { passcodes: [], install: [], batch: [], probe: [], put: [], refreshList: 0, login: [], remoteLogin: [] };

const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 1000, height: 900 } });
const page = await ctx.newPage();
await page.addInitScript(() => localStorage.setItem('walkthrough_done', '1'));
// Connections cards start collapsed (provider-collapse.js); these checks drive controls inside the vendor bodies, so open them all.
await page.addInitScript(() => sessionStorage.setItem('mc.providerCardsOpen.v1', JSON.stringify({claude:true,codex:true,gemini:true,qwen:true,opencode:true,aider:true})));
const pageErrors = [];
page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));

await page.route('**/*', (route) => {
  const req = route.request();
  const url = new URL(req.url());
  const path = url.pathname;
  const json = (body, status = 200) => route.fulfill({
    status, contentType: 'application/json', body: JSON.stringify(body) });

  if (path === '/' || path === '/index.html')
    return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8',
      body: readFileSync(resolve(STATIC_ROOT, 'index.html'), 'utf8') });
  if (path.startsWith('/static/')) {
    const file = normalize(join(STATIC_ROOT, path.slice('/static/'.length)));
    if (file.startsWith(STATIC_ROOT) && existsSync(file)) {
      const type = file.endsWith('.js') ? 'text/javascript; charset=utf-8'
        : file.endsWith('.css') ? 'text/css; charset=utf-8' : 'application/octet-stream';
      return route.fulfill({ status: 200, contentType: type, body: readFileSync(file, 'utf8') });
    }
    return route.abort();
  }
  if (path === '/api/projects') return json([]);
  if (path === '/api/local-auth/status') return json({ configured: true });
  if (path === '/api/config' && req.method() === 'PUT') {
    const body = JSON.parse(req.postData() || '{}');
    calls.put.push(body);
    config = { ...config, ...body };
    return json({ ok: true });
  }
  if (path === '/api/config') return json(config);
  if (path === '/api/agent/providers') {
    if (url.searchParams.get('refresh') === '1') calls.refreshList++;
    return json({ providers: providers.map(p => ({ ...p, default: p.name === config.default_provider })),
                  default: config.default_provider });
  }
  if (path === '/api/agent/providers/install-launch') {
    calls.batch.push(JSON.parse(req.postData() || '{}').names);
    calls.passcodes.push(JSON.parse(req.postData() || '{}').passcode);
    return json({ ok: true, installed: JSON.parse(req.postData() || '{}').names });
  }
  let m = path.match(/^\/api\/agent\/provider\/([^/]+)\/install-launch$/);
  if (m) { calls.install.push(m[1]); calls.passcodes.push(JSON.parse(req.postData() || '{}').passcode); return json({ ok: true }); }
  m = path.match(/^\/api\/agent\/([^/]+)\/auth-probe$/);
  if (m) {
    calls.probe.push(m[1]);
    return json({ ok: true, status: 'ok', last_checked: 'now' });
  }
  m = path.match(/^\/api\/agent\/provider\/([^/]+)\/login-launch$/);
  if (m || path === '/api/claude/login-launch') {
    if (JSON.parse(req.postData() || '{}').passcode !== 'smoke-login-pass')
      return json({ error: 'bad_passcode' }, 403);
    const provider = m ? m[1] : 'claude';
    calls.login.push(provider);
    return json({ ok: true, verified: false, command: provider });
  }
  // The unified Sign in button always tries this first; canned to mirror
  // remote_login (true = capable via URL-capture/PTY, false = the caller
  // must fall back to login-launch above — see agent_routes.py
  // agent_auth_login_remote's real remote_capable:false branch).
  m = path.match(/^\/api\/agent\/([^/]+)\/auth-login-remote$/);
  if (m) {
    calls.remoteLogin.push(m[1]);
    const p = providers.find(x => x.name === m[1]);
    if (p && p.remote_login) return json({ ok: true, remote_capable: true, status: 'url_ready', url: `https://example.test/${m[1]}` });
    return json({ ok: false, remote_capable: false, error: `${m[1]} needs a real console to sign in.` });
  }
  return route.abort();
});

const openProviders = async () => {
  await page.evaluate(() => window.closeModalById && window.closeModalById('__settings'));
  await page.evaluate(() => window.openSettings());
  await page.waitForSelector('#settings-providers-section', { state: 'attached', timeout: 10000 });
  await page.evaluate(() => {
    window.drillSettings('providers');
    // Providers opens as a sub-list; choose the section that holds the vendor rows.
    const pane = document.querySelector('#settings-detail .settings-detail-pane[data-cat="providers"]');
    const i = [...pane.children].filter((el) => el.classList.contains('settings-section')).findIndex((s) => s.id === 'settings-providers-section');
    if (i >= 0) window.drillSettingsSub(i);
  });
  await page.waitForFunction(
    () => { const s = document.getElementById('settings-providers-section');
            return s && s.offsetParent !== null; }, { timeout: 5000 });
};

// Everything that can differ between two vendors in the same state, blanked.
// The API-key field (.prov-row-extra) and the checked Default radio are
// per-vendor DATA (does this vendor take a key; is it the default), not
// layout, so they are stripped before comparing.
const normalise = (html, p) => html
  .replace(/<div class="prov-row-extra"[\s\S]*?<\/button>\s*<\/div>/, '')
  .replace(/ checked=""/g, '')
  .split(p.name).join('@N').split(p.display_name).join('@D');

const readRows = () => page.evaluate(() => {
  const norm = (row) => ({
    name: row.dataset.provider,
    html: row.outerHTML,
    head: !!row.querySelector('label.prov-row-head'),
    nameEl: !!row.querySelector('.prov-row-name'),
    state: (row.querySelector('.prov-row-state') || {}).textContent || '',
    actions: !!row.querySelector('.prov-row-actions'),
    def: !!row.querySelector('.prov-row-actions input[type=radio]'),
    signIn: !!row.querySelector('.prov-sign-in'),
    check: !!row.querySelector('.prov-check'),
    install: !!row.querySelector('.prov-install'),
    // the batch-install tick lives on the card header (provider-collapse.js), so it stays reachable while collapsed
    select: !!row.closest('.prov-card').querySelector('.prov-card-head .prov-row-select') && !row.querySelector('.prov-row-select'),
  });
  return [...document.querySelectorAll('#settings-providers-section .prov-row')].map(norm);
});

const assertLayout = async (label) => {
  const rows = await readRows();
  const by = Object.fromEntries(rows.map(r => [r.name, r]));
  check(rows.length === providers.length,
    `[${label}] one row per provider (${rows.length})`,
    `[${label}] expected ${providers.length} rows, got ${rows.length}`);
  check(rows.every(r => r.head && r.nameEl && r.state),
    `[${label}] every row has head + name + state pill`,
    `[${label}] a row is missing its head/name/state: ${JSON.stringify(rows.map(r => [r.name, r.head, r.nameEl, r.state]))}`);
  const installed = rows.filter(r => providers.find(p => p.name === r.name).installed);
  check(installed.every(r => r.actions && r.def && r.signIn && r.check && !r.install),
    `[${label}] every installed row has Default + Sign in + Check status (and no Install)`,
    `[${label}] installed rows differ in action set: ${JSON.stringify(installed.map(r => [r.name, r.def, r.signIn, r.check, r.install]))}`);
  check(by.qwen.install && by.qwen.select && !by.qwen.check && by.qwen.state === 'not installed',
    `[${label}] uninstalled row: Install + batch tick-box, no Sign in/Check`,
    `[${label}] uninstalled row wrong: ${JSON.stringify(by.qwen)}`);
  check(installed.every(r => !r.html.includes('prov-sign-in-remote')),
    `[${label}] no separate "Sign in remotely" button — collapsed into the one Sign in button`,
    `[${label}] a stray remote-login button remains: ${JSON.stringify(installed.filter(r => r.html.includes('prov-sign-in-remote')).map(r => r.name))}`);
  check(!by.claude.html.includes('prov-row-extra') && by.codex.html.includes('prov-row-extra')
        && by.gemini.html.includes('prov-row-extra'),
    `[${label}] the only per-vendor addition is the API-key field, on vendors that take a key (Claude signs in via OAuth)`,
    `[${label}] API-key field placement wrong`);
  const c = normalise(by.claude.html, providers[0]);
  const x = normalise(by.codex.html, providers[1]);
  check(c === x,
    `[${label}] Claude row is identical to Codex row (same state) once name/label are blanked`,
    `[${label}] Claude row differs structurally from Codex row:\n${c}\n---\n${x}`);
  // "saved" follows the server's key_saved, never the sign-in state: Codex is
  // signed in with no key, Gemini has a key and is not signed in.
  const boxes = await page.evaluate(() => ['codex', 'gemini'].map((n) => {
    const el = document.getElementById(`settings-prov-key-${n}`);
    return { text: el?.placeholder, value: el?.value, shown: !!el?.getBoundingClientRect().width };
  }));
  check(boxes[0].shown && boxes[0].text === 'paste API key' && boxes[0].value === '',
    `[${label}] signed in without a saved key: the key box does not say saved`,
    `[${label}] codex key box: ${JSON.stringify(boxes[0])}`);
  check(boxes[1].shown && boxes[1].text === '(saved, paste to replace)' && boxes[1].value === '',
    `[${label}] key saved: the key box says so, even when not signed in`,
    `[${label}] gemini key box: ${JSON.stringify(boxes[1])}`);
  const geo = await page.evaluate(() => {
    const body = document.getElementById('settings-body');
    const win = document.getElementById('settings-body').closest('.modal-window') || body;
    const wr = win.getBoundingClientRect();
    const out = [];
    document.querySelectorAll('#settings-providers-section button, #settings-providers-section input').forEach(el => {
      const r = el.getBoundingClientRect();
      if (r.width && (r.right > wr.right + 1 || r.left < wr.left - 1)) out.push(el.className || el.tagName);
    });
    return { overflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth,
             bodyOverflow: body.scrollWidth - body.clientWidth, clipped: out };
  });
  check(geo.overflowX <= 1 && geo.bodyOverflow <= 1 && geo.clipped.length === 0,
    `[${label}] no horizontal overflow, no control outside the window`,
    `[${label}] overflow: ${JSON.stringify(geo)}`);
};

try {
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => typeof window.openSettings === 'function'
    && typeof window._renderProviderRow === 'function', { timeout: 20000 });

  // ── desktop ────────────────────────────────────────────────────────────
  await openProviders();
  await assertLayout('desktop');
  if (process.env.MC_SMOKE_SHOT) await page.waitForTimeout(900);
  if (process.env.MC_SMOKE_SHOT) await page.screenshot({ path: process.env.MC_SMOKE_SHOT.replace(/(\.\w+)?$/, '-desktop$1') });

  // ── wiring ─────────────────────────────────────────────────────────────
  // MC-1030: install-launch is human-only, so each Install click raises the
  // dashboard-passcode prompt; nothing is sent until it is answered.
  const answerPasscode = async (pc) => {
    await page.waitForSelector('input[id^="hp-passcode-"]', { timeout: 10000 });
    await page.fill('input[id^="hp-passcode-"]', pc);
    await page.click('.modal-layer button.btn-add:has-text("Confirm")');
  };
  await page.click('#settings-providers-section .prov-row[data-provider="qwen"] .prov-install');
  await page.waitForSelector('input[id^="hp-passcode-"]', { timeout: 10000 });
  check(calls.install.length === 0, 'Install raises the passcode prompt first (nothing sent yet)',
    `install calls before the prompt was answered: ${calls.install}`);
  await answerPasscode('smoke-pass-1');
  await page.waitForFunction(() => document.getElementById('prov-install-msg-qwen')?.textContent.includes('terminal opened'));
  check(calls.install.join() === 'qwen', 'Install -> POST provider/qwen/install-launch',
    `install calls: ${calls.install}`);
  check(calls.passcodes[0] === 'smoke-pass-1', 'Install request carries the retyped passcode',
    `passcodes: ${calls.passcodes}`);

  await page.check('#settings-providers-section .prov-card[data-prov-card="qwen"] .prov-card-head .settings-prov-install-sel');
  await page.click('#settings-prov-install-selected');
  await answerPasscode('smoke-pass-2');
  await page.waitForFunction(() => document.getElementById('prov-install-msg-qwen')?.textContent.includes('terminal opened'));
  check(calls.batch.length === 1 && calls.batch[0].join() === 'qwen',
    'Install selected -> ONE batch request naming the ticked vendor',
    `batch calls: ${JSON.stringify(calls.batch)}`);
  check(calls.passcodes[1] === 'smoke-pass-2', 'Install selected request carries the retyped passcode',
    `passcodes: ${calls.passcodes}`);

  await page.click('#settings-providers-section .prov-row[data-provider="gemini"] .prov-sign-in');
  await page.waitForSelector('input[id^="hp-passcode-"]');
  check(calls.login.length === 0, 'Host sign-in waits for the dashboard passcode', 'Host sign-in started before approval');
  await answerPasscode('smoke-login-pass');
  await page.waitForSelector('input[id^="hp-passcode-"]', { state: 'detached' });
  check(calls.remoteLogin.join() === 'gemini' && calls.login.join() === 'gemini',
    'Sign in -> tries auth-login-remote first, falls back to provider/gemini/login-launch when remote_capable:false',
    `remoteLogin calls: ${calls.remoteLogin}, login calls: ${calls.login}`);

  for (const entry of ['claudeAuthenticate', 'settingsClaudeLogin']) {
    const done = page.evaluate(name => window[name](), entry);
    await answerPasscode('smoke-login-pass');
    await done;
  }
  check(calls.login.join() === 'gemini,claude,claude',
    'Both legacy Claude actions submit the dashboard passcode', `login calls: ${calls.login}`);

  // THE REGRESSION THIS PINS (Ron, 2026-09-22, from his phone): when the CLI
  // DOES hand back an OAuth URL, that URL is the only way to sign in from a
  // device that cannot see the host's browser. _renderRemoteLoginBox placed it
  // at [data-remote-login-anchor], an attribute the old provider-settings.js
  // row emitted and the unified _renderProviderRow did not — so the lookup
  // found nothing, `if (!anchor) return` fired, and Sign in was a dead button
  // over the tunnel with no error anywhere. Assert the box, the link and the
  // paste-the-code input actually land in the DOM.
  await page.click('#settings-providers-section .prov-row[data-provider="codex"] .prov-sign-in');
  await page.waitForTimeout(150);
  const remoteBox = await page.evaluate(() => {
    const b = document.getElementById('settings-remote-login-codex');
    if (!b) return null;
    const a = b.querySelector('a');
    return { href: a && a.getAttribute('href'), code: !!b.querySelector('input'),
             submit: /settingsRemoteLoginSubmitCode/.test(b.innerHTML),
             visible: b.getBoundingClientRect().width > 0 };
  });
  check(remoteBox && remoteBox.href === 'https://example.test/codex' && remoteBox.code
        && remoteBox.submit && remoteBox.visible,
    'Sign in with a captured URL renders the link + paste-the-code box in the row',
    `remote login box: ${JSON.stringify(remoteBox)}`);

  await page.check('#settings-providers-section .prov-row[data-provider="codex"] input[type=radio]');
  await page.waitForFunction(() => document.querySelector(
    '#settings-providers-section .prov-row[data-provider="codex"] input[type=radio]')?.checked);
  // Default radio stages a vendor-preference draft (cbab4e22); Save opens the
  // human-proof passcode modal (MC-995) before any PUT /api/config.
  await page.click('#vendor-draft-save');
  await page.waitForSelector('[data-modal-id^="__human-proof-"]', { timeout: 5000 });
  await page.evaluate(() => {
    const win = document.querySelector('[data-modal-id^="__human-proof-"]');
    const modalId = win.dataset.modalId;
    document.getElementById(`hp-passcode-${modalId}`).value = 'smoke-dash-passcode';
    window._hpSubmit(modalId);
  });
  for (let i = 0; i < 20 && !calls.put.some(b => b.default_provider === 'codex'); i++) {
    await page.waitForTimeout(50);
  }
  check(calls.put.some(b => b.default_provider === 'codex'), 'Default radio -> PUT default_provider=codex',
    `puts: ${JSON.stringify(calls.put)}`);

  // MC-1025: the daily CLI update's last result sits in the row's detail line
  // (amber when it needs attention), and the section carries the on-by-default
  // toggle, saved through the same passcode-gated PUT as every other setting.
  const cliText = await page.textContent(
    '#settings-providers-section .prov-row[data-provider="gemini"] .prov-cli-update');
  check(/Auto-update failed.*EACCES/.test(cliText || ''), 'row shows the last CLI auto-update result',
    `cli-update text: ${cliText}`);
  check(await page.locator('#settings-providers-section .prov-row[data-provider="codex"] .prov-cli-update').count() === 0,
    'a row with no check on record shows no CLI-update line');
  check(await page.locator('#settings-cli-auto-update.on').count() === 1,
    'CLI auto-update toggle is ON when config has no value (default on)');
  await page.click('#settings-cli-auto-update');
  await page.click('#vendor-draft-save');
  await page.waitForSelector('[data-modal-id^="__human-proof-"]', { timeout: 5000 });
  await page.evaluate(() => {
    const win = document.querySelector('[data-modal-id^="__human-proof-"]');
    const modalId = win.dataset.modalId;
    document.getElementById(`hp-passcode-${modalId}`).value = 'smoke-dash-passcode';
    window._hpSubmit(modalId);
  });
  for (let i = 0; i < 20 && !calls.put.some(b => b.cli_auto_update_enabled === false); i++) {
    await page.waitForTimeout(50);
  }
  check(calls.put.some(b => b.cli_auto_update_enabled === false),
    'CLI auto-update toggle -> PUT cli_auto_update_enabled=false',
    `puts: ${JSON.stringify(calls.put)}`);

  const geminiTitle = await page.getAttribute(
    '#settings-providers-section .prov-row[data-provider="gemini"] .prov-check', 'title');
  check(/quota/i.test(geminiTitle || ''), 'Gemini Check status discloses the quota cost',
    `gemini Check status title: ${geminiTitle}`);

  providers.find(p => p.name === 'gemini').auth_status = 'ok';
  await page.click('#settings-providers-section .prov-row[data-provider="gemini"] .prov-check');
  await page.waitForFunction(() => document.querySelector(
    '#settings-providers-section .prov-row[data-provider="gemini"] .prov-row-state')?.textContent === 'signed in');
  check(calls.probe.join() === 'gemini', 'Check status -> POST gemini/auth-probe, pill flips to signed in',
    `probe calls: ${calls.probe}`);

  await page.click('#settings-prov-check-status');
  await page.waitForFunction(() => true);
  await page.waitForTimeout(150);
  check(calls.refreshList === 1, 'Check setup status -> GET /api/agent/providers?refresh=1',
    `refresh fetches: ${calls.refreshList}`);

  // ── mobile ─────────────────────────────────────────────────────────────
  providers.find(p => p.name === 'gemini').auth_status = 'not_logged_in';
  await page.setViewportSize({ width: 390, height: 844 });
  await openProviders();
  await assertLayout('390px');
  if (process.env.MC_SMOKE_SHOT) await page.waitForTimeout(900);
  if (process.env.MC_SMOKE_SHOT) await page.screenshot({ path: process.env.MC_SMOKE_SHOT.replace(/(\.\w+)?$/, '-390$1') });

  // ── setup step: same row shape + pre-ticked ready vendors ───────────────
  await page.setViewportSize({ width: 1000, height: 900 });
  await page.evaluate(() => window.closeModalById('__settings'));
  // No saved default (a first run) so the step is not skipped, then past Welcome.
  await page.evaluate(async () => { _globalConfig.default_provider = ''; await _ensureAgentProviders(true); window.startFirstRun({rerun: true}); });
  await page.waitForSelector('#setup-overlay', { timeout: 5000 });
  await page.evaluate(() => window.setupNext());
  await page.waitForSelector('#setup-overlay input[name="setup-provider"]', { timeout: 5000 });
  const tour = await page.evaluate(() => [...document.querySelectorAll('#setup-overlay .prov-row')].map(r => ({
    name: r.dataset.provider,
    ticked: r.querySelector('input[name="setup-provider"]').checked,
    head: !!r.querySelector('label.prov-row-head'),
    state: r.querySelector('.prov-row-state').textContent,
  })));
  check(tour.length === providers.length && tour.every(r => r.head),
    'setup step renders the shared row (same head/name/state skeleton) for every vendor',
    `setup rows: ${JSON.stringify(tour)}`);
  const ticked = tour.filter(r => r.ticked).map(r => r.name).sort().join();
  check(ticked === 'claude,codex',
    'setup pre-ticks vendors that are installed AND signed in (claude, codex), not the rest',
    `pre-ticked: ${ticked}`);

  pageErrors.length === 0 ? ok('no uncaught page errors throughout')
    : pageErrors.forEach(e => fail('uncaught: ' + e));
} finally {
  await ctx.close();
  await browser.close();
}

console.log(bad ? `\nFAILED (${bad})` : '\nALL PASS');
process.exit(bad ? 1 : 0);
