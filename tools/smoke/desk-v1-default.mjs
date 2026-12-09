#!/usr/bin/env node
/** Real-server default routing on a disposable server. Never ports 5199/5200.
 * node tools/smoke/desk-v1-default.mjs
 *   Launches its own server: fresh MC_DATA_DIR, free loopback port, and an
 *   isolated vault (CLAYRUNE_HOME in a temp dir, CLAYRUNE_SECRETS_KEY_BACKEND=file)
 *   so it can never mint or read a key in the operator's real ~/.clayrune or OS
 *   keyring. MC_PYTHON picks the interpreter (default: python).
 * MC_SMOKE_BASE_URL=http://127.0.0.1:<test-port> MC_DATA_DIR=<dir> node tools/smoke/desk-v1-default.mjs
 *   Attach to a server you started yourself. YOU must start it with the same
 *   isolation (see docs/DESK_V1_DEFAULT.md); this mode cannot check it.
 * Completes onboarding on the disposable MC_DATA_DIR. No config mocks,
 * Desk-setting writes, sign-ins or publishing.
 */
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded } from './_static.mjs';
import { registerBrowserSmokeProcess } from './browser-smoke-processes.mjs';

const repo = fileURLToPath(new URL('../../', import.meta.url));
const FLASK = 'from server import app, PORT; app.run(host="127.0.0.1", port=PORT, use_reloader=False, threaded=True)';
let server = null;
const scratch = [];

const freePort = () => new Promise((ok, fail) => {
  const probe = createServer();
  probe.once('error', fail);
  probe.listen(0, '127.0.0.1', () => { const { port } = probe.address(); probe.close(() => ok(port)); });
});

// Starts the route-only Flask app against throwaway data + vault dirs.
const launchDisposable = async () => {
  const port = await freePort();
  assert(![5199, 5200].includes(port), 'free port must not be 5199/5200');
  const dataDir = mkdtempSync(resolve(tmpdir(), 'desk-default-data-'));
  const home = mkdtempSync(resolve(tmpdir(), 'desk-default-home-'));
  scratch.push(dataDir, home);
  const env = {
    ...process.env, MC_DATA_DIR: dataDir, MC_PORT: String(port), MC_REMOTE_ENABLED: '0',
    CLAYRUNE_HOME: home, CLAYRUNE_SECRETS_KEY_BACKEND: 'file',
  };
  server = spawn(process.env.MC_PYTHON || 'python', ['-u', '-c', FLASK], { cwd: repo, env, stdio: 'ignore' });
  await registerBrowserSmokeProcess(server.pid, 'desk-v1-default disposable server', 'python -u -c <flask app.run>');
  const url = `http://127.0.0.1:${port}/`;
  for (let i = 0; i < 120; i++) {
    assert(server.exitCode === null, 'disposable server exited during start-up');
    try { if ((await fetch(new URL('/api/config', url))).ok) return { url, dataDir, home }; } catch { /* not up yet */ }
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error('disposable server did not answer /api/config within 60 s');
};

const teardown = () => {
  // Only the PID this script started, with its tree; never by image name.
  if (server && server.exitCode === null) {
    if (process.platform === 'win32') spawnSync('taskkill', ['/T', '/F', '/PID', String(server.pid)]);
    else server.kill('SIGKILL');
  }
  for (const dir of scratch) rmSync(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
};

let baseUrl = process.env.MC_SMOKE_BASE_URL;
let dataDirPath = process.env.MC_DATA_DIR;
if (!baseUrl) {
  try { ({ url: baseUrl, dataDir: dataDirPath } = await launchDisposable()); } catch (e) { teardown(); throw e; }
}
const base = new URL(baseUrl || 'http://invalid/');
assert(['127.0.0.1', 'localhost'].includes(base.hostname)
  && base.port && !['5199', '5200'].includes(base.port),
'MC_SMOKE_BASE_URL must name an isolated loopback test port, never 5199/5200');
assert(dataDirPath, 'MC_DATA_DIR must name the disposable server data directory');

let passed = 0;
const check = (condition, message) => {
  assert(condition, message);
  console.log('  PASS ' + message);
  passed++;
};
const browser = await chromium.launch({ headless: true });
const shots = new URL('../../_scratch/desk_v1_default/', import.meta.url);
mkdirSync(shots, { recursive: true });
try {
  const response = await fetch(new URL('/api/config', base));
  assert(response.ok, 'live config API responds');
  const config = await response.json();
  check(config.desk_v1 === true && config.desk_v1_live === true, 'server supplies live Desk defaults');
  const saved = JSON.parse(readFileSync(resolve(dataDirPath, 'config.json'), 'utf8'));
  check(saved.desk_v1 === true && saved.desk_v1_default_migrated === true,
    'isolated config durably records the default migration');
  // Fresh-install setup deliberately minimizes other panels. Finish only that
  // wizard through its real endpoint before exercising normal Desk/Settings UI.
  const setup = await fetch(new URL('/api/setup/complete', base), { method: 'POST' });
  check(setup.ok, 'disposable server completes onboarding before UI checks');
  for (const width of [1440, 390]) {
    const context = await browser.newContext({ viewport: { width, height: 900 } });
    try {
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.goto(base.href, { waitUntil: 'domcontentloaded' });
      await deskLoaded(page);
      await page.waitForFunction(() => typeof window.openDesk === 'function'
        && typeof _globalConfig !== 'undefined' && _globalConfig.desk_v1 === true);
      const workspace = page.waitForResponse(r => new URL(r.url()).pathname === '/api/desk/workspace');
      await page.evaluate(() => window.openDesk());
      const live = await workspace;
      await page.locator('.desk-v1-shell .desk-v1-calendar-home').waitFor();
      check(live.ok(), `[${width}] default Desk reads the live workspace`);
      const shell = await page.locator('.desk-v1-shell').innerText();
      check(!shell.includes('Demo data - not your workspace'), `[${width}] default Desk has no demo banner`);
      await page.evaluate(() => window.openSettings());
      const settings = page.locator('#settings-body');
      await settings.locator('.settings-list-row').first().waitFor();
      const legacyToggle = settings.locator(`.settings-toggle[onclick*="'desk_v1'"]`);
      check(await legacyToggle.count() === 0, `[${width}] Settings has no legacy Desk toggle`);
      await page.screenshot({ path: fileURLToPath(new URL(`settings-${width}.png`, shots)), animations: 'disabled' });
      check(errors.length === 0, `[${width}] real page opens without uncaught errors: ${errors.join('; ')}`);
    } finally {
      await context.close();
    }
  }
  console.log(`${passed} passed`);
} finally {
  await browser.close();
  teardown();
}
