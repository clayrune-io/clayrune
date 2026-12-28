// Use the real pane blueprint and modules with temporary profiles and a local site.
import { chromium } from 'playwright';
import { spawn } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { once } from 'node:events';
import { fileURLToPath } from 'node:url';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import net from 'node:net';
import { registerBrowserSmokeProcess } from './browser-smoke-processes.mjs';

const repo = fileURLToPath(new URL('../../', import.meta.url));

export async function paneFixture() {
  const listener = net.createServer().listen(0, '127.0.0.1');
  await once(listener, 'listening');
  const { port } = listener.address();
  await new Promise(resolve => listener.close(resolve));
  const tmp = mkdtempSync(join(tmpdir(), 'pane-fixture-'));
  const child = spawn(process.env.PYTHON || 'python',
    [join(repo, 'tools/smoke/browser_pane_harness.py'), String(port), tmp],
    { cwd: repo, stdio: ['pipe', 'pipe', 'pipe'] });
  const exit = once(child, 'exit');
  let output = '';
  let launcher;
  let browser;

  async function close() {
    try {
      await browser?.close();
      await launcher?.close();
      child.stdin.end();
      const timer = setTimeout(() => child.kill(), 8000);
      try { await exit; } finally { clearTimeout(timer); }
    } finally {
      rmSync(tmp, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
    }
  }

  try {
    const ready = new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(`Harness startup timed out\n${output}`)), 30_000);
      child.stdout.on('data', chunk => {
        output += chunk;
        if (/READY \d+ \d+/.test(output)) { clearTimeout(timer); resolve(); }
      });
      child.stderr.on('data', chunk => { output += chunk; });
      exit.then(([code]) => { clearTimeout(timer); reject(new Error(`Harness exited ${code}\n${output}`)); });
    });
    await registerBrowserSmokeProcess(child.pid, 'Browser smoke harness', 'browser_pane_harness.py');
    await ready;
    launcher = await chromium.launchServer();
    await registerBrowserSmokeProcess(launcher.process().pid, 'Browser smoke viewer', 'Playwright Chromium');
    browser = await chromium.connect(launcher.wsEndpoint());
  } catch (error) {
    await close();
    throw error;
  }

  const base = `http://127.0.0.1:${port}`;
  const api = (path, data, agent = false) => fetch(base + path, data ? {
    method: 'POST', body: JSON.stringify(data), headers: {
      'Content-Type': 'application/json', ...(agent && { 'X-Harness-Agent': '1' }),
    },
  } : undefined);

  async function open(url, width, { sse = false } = {}) {
    const mobile = width < 960;
    const context = await browser.newContext({ viewport: { width, height: 840 }, hasTouch: mobile });
    const page = await context.newPage();
    if (sse) await page.route('**/api/browser/frames?*', route => route.abort());
    await page.goto(base);
    await page.waitForFunction(() => typeof window.openBrowserPane === 'function');
    const launched = page.waitForResponse(res => res.url().endsWith('/api/browser/launch'));
    await page.evaluate(target => window.openBrowserPane(target, 'smoke'), url);
    const { session_id: sid } = await (await launched).json();
    await page.waitForFunction(() => document.querySelector('[data-bp="screen"]')?.naturalWidth > 0);
    return { context, page, sid, mobile, async close() {
      await api('/api/browser/stop', { session_id: sid });
      await context.close();
    } };
  }

  return { open, close, api, log: () => output };
}
