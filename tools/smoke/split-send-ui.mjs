import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync } from 'node:fs';
import { resolve } from 'node:path';
import { once } from 'node:events';
import { chromium } from 'playwright';

const [python, outputDir, argPort] = process.argv.slice(2);
assert(python && outputDir && Number(argPort) > 1024 && argPort !== '5199');
const out = resolve(outputDir);
mkdirSync(out, { recursive: true });
const isolated = mkdtempSync(resolve(out, 'instance-'));
const host = `http://127.0.0.1:${argPort}`;
const fixture = spawn(python, ['tools/smoke/split-send-fixture.py'], {
  env: { ...process.env, MC_DATA_DIR: isolated, CLAYRUNE_HOME: resolve(isolated, '.clayrune'), MC_PORT: argPort },
  stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true,
});
let browser;
let errors = '';
fixture.stderr.on('data', bytes => { errors += bytes.toString(); });
fixture.stdout.on('data', bytes => process.stdout.write(bytes));
const ready = new Promise((resolveReady, reject) => {
  fixture.on('error', reject);
  fixture.on('exit', code => reject(new Error(`Isolated server exited ${code}\n${errors}`)));
  fixture.stdout.on('data', bytes => {
    if (bytes.toString().includes('SPLIT_SMOKE_READY')) resolveReady();
  });
});

try {
  const registration = await fetch('http://localhost:5199/api/processes/register', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      pid: fixture.pid, project_id: 'mission_control', name: 'Split-send smoke server',
      command: `python tools/smoke/split-send-fixture.py on port ${argPort}`,
    }), signal: AbortSignal.timeout(5000),
  });
  assert.equal((await registration.json()).ok, true);
  const startup = setTimeout(() => fixture.kill(), 30_000);
  try { await ready; } finally { clearTimeout(startup); }
  browser = await chromium.launch();
  const project = 'split_send_smoke';
  for (const [width, height, sid] of [[1280, 900, 'parent-wide'], [412, 915, 'parent-phone']]) {
    const context = await browser.newContext({ viewport: { width, height }, isMobile: width < 500, hasTouch: width < 500 });
    const page = await context.newPage();
    const pageErrors = [];
    page.on('pageerror', error => pageErrors.push(error.message));
    const open = async () => {
      await page.waitForFunction(() => typeof window.openConversation === 'function' &&
        typeof window.openProjectModal === 'function');
      await page.evaluate(async ({ project, sid }) => {
        await window.openProjectModal(project);
        await window.openConversation(project, '', sid, true);
      }, { project, sid });
      await page.locator(`#agent-output-${sid}`).waitFor({ state: 'visible' });
    };
    await page.goto(host);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await open();
    const message = 'Check whether the chat composer keeps its attachments.';
    await page.locator(`#agent-followup-${sid}`).fill(message);
    const send = page.locator(width === 1280 ? '.agent-chat-input-row .btn-dispatch:visible'
      : '.agent-chat-input-row .btn-send-arrow:visible');
    const [response] = await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname.endsWith('/agent/send')),
      width === 1280 ? send.click() : send.tap(),
    ]);
    assert.equal(response.status(), 200);
    const addressed = await response.json();
    assert.equal(addressed.route, width === 1280 ? 'queue' : 'steer');
    assert(addressed.waiting_message_id, JSON.stringify(addressed));
    const move = page.getByRole('button', { name: 'Send to new chat', exact: true });
    try {
      await move.waitFor({ state: 'visible', timeout: 6000 });
    } catch (error) {
      const snapshot = await page.evaluate(async ({ project, sid }) => {
        const state = await fetch(`/api/project/${project}/agent/split-send/${sid}`);
        return { width: innerWidth, state: await state.json(),
          output: document.getElementById(`agent-output-${sid}`)?.innerText };
      }, { project, sid });
      console.error(JSON.stringify({ snapshot, pageErrors }));
      throw error;
    }
    await page.reload();
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    if (!(await move.isVisible())) await open();
    await move.waitFor({ state: 'visible' });
    const bubble = page.locator('[data-split-message]').filter({ has: move });
    assert((await bubble.innerText()).includes(message));
    assert(!(await bubble.innerText()).includes('[split-send:'));
    const bounds = await move.boundingBox();
    assert(bounds && bounds.x >= 0 && bounds.x + bounds.width <= width);
    if (width === 412) assert(bounds.height >= 44);
    await move.scrollIntoViewIfNeeded();
    await page.screenshot({ path: resolve(out, `split-send-${width}.png`) });
    await move.click();
    const moved = page.getByRole('button', { name: 'Moved to a new chat', exact: true });
    await moved.waitFor({ state: 'visible' });
    const handoff = await page.evaluate(async ({ project, sid }) => {
      const response = await fetch(`/api/project/${project}/agent/split-send/${sid}`);
      return (await response.json()).items.find(item => item.phase === 'moved');
    }, { project, sid });
    await page.waitForFunction(({ project, child }) =>
      window._userInitiatedConvos(project, true).every(row => row.mc_session_id !== child),
      { project, child: handoff.child });
    await moved.click();
    const back = page.getByRole('button', { name: 'Back to original chat', exact: true });
    await back.waitFor({ state: 'visible' });
    await back.click();
    await moved.waitFor({ state: 'visible' });
    assert.deepEqual(pageErrors, []);
    console.log(`PASS ${width}px: waiting bubble survives reload, moves, and links both ways`);
    await context.close();
  }
} catch (error) {
  if (errors) console.error(errors.slice(-5000));
  throw error;
} finally {
  try { await browser?.close(); } finally {
    if (fixture.exitCode === null && fixture.signalCode === null) {
      const exit = once(fixture, 'exit');
      fixture.kill();
      await exit;
    }
  }
}
