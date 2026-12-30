import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync } from 'node:fs';
import { resolve } from 'node:path';
import { once } from 'node:events';
import { chromium } from 'playwright';

// An optional fourth argument (1280 or 412) runs one width, so both can run side by side.
const [python, outputDir, argPort, onlyWidth] = process.argv.slice(2);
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
    if (onlyWidth && Number(onlyWidth) !== width) continue;
    const context = await browser.newContext({ viewport: { width, height }, isMobile: width < 500, hasTouch: width < 500,
      extraHTTPHeaders: width < 500 ? { 'X-Smoke-Phone-App': '1' } : {} });
    const page = await context.newPage();
    const pageErrors = [];
    page.on('pageerror', error => { pageErrors.push(error.message); console.error(`${width}px page error: ${error.message}`); });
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
    if (width === 1280) {
      const delays = await page.evaluate(async () => {
        const { splitPollDelay } = await import('/static/js/split-send.js');
        const phases = ['waiting', 'withdrawing', 'launching', 'unconfirmed', 'left', 'launch_unknown', 'moved'];
        return phases.map(phase => splitPollDelay([{ phase }]));
      });
      assert.deepEqual(delays, [500, 500, 500, 5000, 5000, 5000, null]);
    }
    const message = 'Check whether the chat composer keeps its attachments.';
    const expectedLine = width === 1280 ? `> [queued] Ron: ${message}` : `\n> Ron: ${message}\n`;
    const output = page.locator(`#agent-output-${sid}`);
    const send = page.locator(width === 1280 ? '.agent-chat-input-row .btn-dispatch:visible'
      : '.agent-chat-input-row .btn-send-arrow:visible');
    const ids = [];
    const moveButton = bubble => bubble.getByRole('button', { name: 'Send to new chat', exact: true });
    const bubbleFor = id => output.locator(`[data-split-message="${id}"]:not([data-split-copy])`);
    for (let copy = 0; copy < 2; copy++) {
      await page.locator(`#agent-followup-${sid}`).fill(message);
      const [response] = await Promise.all([
        page.waitForResponse(response => new URL(response.url()).pathname.endsWith('/agent/send')),
        width === 1280 ? send.click() : send.tap(),
      ]);
      assert.equal(response.status(), 200);
      const addressed = await response.json();
      assert.equal(addressed.route, width === 1280 ? 'queue' : 'steer');
      assert(addressed.waiting_message_id && !ids.includes(addressed.waiting_message_id), JSON.stringify(addressed));
      ids.push(addressed.waiting_message_id);
      await moveButton(bubbleFor(ids[copy])).waitFor({ state: 'visible' });
    }
    const checkBindings = async () => {
      for (const id of ids) {
        const bubble = bubbleFor(id);
        await moveButton(bubble).waitFor({ state: 'visible' });
        assert((await bubble.innerText()).includes(message));
        assert.equal(await bubble.locator(':scope > div[dir="auto"]').first().innerText(), `> Ron: ${message}`);
      }
      const marked = output.locator('[data-split-message]');
      assert.deepEqual(await marked.evaluateAll(bubbles => bubbles.map(b => b.dataset.splitMessage)), ids);
    };
    const readStatus = () => page.evaluate(async ({ project, sid }) => {
      const response = await fetch(`/api/project/${project}/agent/status`);
      return (await response.json()).sessions.find(session => session.session_id === sid);
    }, { project, sid });
    const beforeReload = await readStatus();
    const addressedPositions = Object.keys(beforeReload.split_message_ids).map(Number);
    assert.deepEqual(Object.values(beforeReload.split_message_ids), ids);
    assert.deepEqual(addressedPositions.map(index => beforeReload.log_lines[index]), [expectedLine, expectedLine]);
    const streamed = await page.evaluate(({ project, sid, since }) => new Promise((resolve, reject) => {
      const stream = new EventSource(`/api/project/${project}/agent/stream?session=${sid}&since=${since}`);
      const lines = [];
      const timer = setTimeout(() => {
        stream.close();
        reject(new Error('Did not receive two waiting lines on the stream'));
      }, 5000);
      stream.onmessage = event => {
        const data = JSON.parse(event.data);
        if (data.type !== 'output') return;
        lines.push([data.split_message_id, data.text]);
        if (lines.length === 2) {
          clearTimeout(timer);
          stream.close();
          resolve(lines);
        }
      };
    }), { project, sid, since: addressedPositions[0] });
    assert.deepEqual(streamed, ids.map(id => [id, expectedLine]));
    assert.deepEqual(await page.evaluate(({ log, positions, expectedLine, message }) => {
      const detect = window.mcSendTimeout.hasNewPrompt;
      const baseline = log.slice(0, positions[1]);
      return [detect(baseline, log, message), detect(baseline, [...baseline, expectedLine], message),
        detect(baseline, baseline.slice(), message)];
    }, { log: beforeReload.log_lines, positions: addressedPositions, expectedLine, message }), [true, true, false]);
    await checkBindings();

    await page.reload();
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    if (!(await output.isVisible())) await open();
    await checkBindings();
    if (width === 412) {
      const [first, waiting] = await page.evaluate(({ sid, id }) => {
        const output = document.getElementById(`agent-output-${sid}`);
        const first = output.querySelector('.agent-line-prompt > div[dir="auto"]');
        const waiting = output.querySelector(`[data-split-message="${id}"] > div[dir="auto"]`);
        return [first.offsetTop - first.parentElement.offsetTop,
          waiting.offsetTop - waiting.parentElement.offsetTop];
      }, { sid, id: ids[0] });
      assert.equal(waiting, first);
    }
    const move = moveButton(bubbleFor(ids[1]));
    const bounds = await move.boundingBox();
    assert(bounds && bounds.x >= 0 && bounds.x + bounds.width <= width);
    if (width === 412) assert(bounds.height >= 44);
    await move.scrollIntoViewIfNeeded();
    await page.screenshot({ path: resolve(out, `split-send-${width}.png`) });

    if (width === 1280) {
      const result = await page.request.post(`${host}/__split_smoke/rebuild/${sid}`);
      assert.equal(result.status(), 200);
      const rebuilt = await readStatus();
      assert.equal(rebuilt.log_epoch, 1);
      assert.equal(rebuilt.log_lines.filter(line => line === expectedLine).length, 3);
      assert.deepEqual(Object.values(rebuilt.split_message_ids), ids);
      assert.notDeepEqual(Object.keys(rebuilt.split_message_ids).map(Number), addressedPositions);
      await page.evaluate(({ project, sid }) => window._reconcileAgentBuffer(project, sid), { project, sid });
      await checkBindings();
      await page.reload();
      await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
      if (!(await output.isVisible())) await open();
      await checkBindings();
      console.log('PASS server trim at 2000 lines and buffer rebuild preserve both identities');
    }
    await move.click();
    const moved = page.getByRole('button', { name: 'Moved to a new chat', exact: true });
    await moved.waitFor({ state: 'visible' });
    assert(await bubbleFor(ids[1]).getByRole('button', { name: 'Moved to a new chat', exact: true }).isVisible());
    assert(await moveButton(bubbleFor(ids[0])).isVisible());
    const handoff = await page.evaluate(async ({ project, sid }) => {
      const response = await fetch(`/api/project/${project}/agent/split-send/${sid}/read`, { method: 'POST' });
      return (await response.json()).items.find(item => item.phase === 'moved');
    }, { project, sid });
    const row = page.locator(`.conv-row[data-mcsid="${handoff.child}"]`).first();
    // The row is there on the click, not on the list's next 15 s look. The phone
    // shows the list once you go back to it.
    if (width === 412) await page.locator('button:visible', { hasText: '←' }).first().tap();
    await row.waitFor({ state: 'visible', timeout: 3000 });
    assert((await row.locator('.conv-name').innerText()).includes(message));
    await page.screenshot({ path: resolve(out, `split-send-list-${width}.png`) });
    if (width === 412) await open();
    await moved.click();
    const back = page.getByRole('button', { name: 'Back to original chat', exact: true });
    await back.waitFor({ state: 'visible' });
    // The moved chat has already reported back here, and still keeps its row.
    if (width === 1280) {
      await row.waitFor({ state: 'visible' });
      assert((await row.locator('.conv-name').innerText()).includes(message));
      await page.screenshot({ path: resolve(out, `split-send-rail-${width}.png`) });
    }
    await back.click();
    await moved.waitFor({ state: 'visible' });
    assert.deepEqual(pageErrors, []);
    console.log(`PASS ${width}px: identical sends survive reload, the selected copy moves, and both chats link`);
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
