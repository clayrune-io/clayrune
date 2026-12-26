#!/usr/bin/env node
// Real chat renderer with fixture transcripts. SMOKE_ROOT selects the app sources.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(process.env.SMOKE_ROOT || resolve(here, '..', '..'));
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const assets = loadStaticJsCss(root);
const project = JSON.parse(readFileSync(resolve(here, 'fixtures/projects.json'), 'utf8'))[0];
const origin = 'http://mc.smoke.test';
const pid = 'retained_parts';
const sid = 'retained0001';
const time = (seconds) => new Date(Date.UTC(2026, 11, 25, 20, 0, seconds)).toISOString();
const part = (name, seconds) => ({
  log_lines: ['\n> Ron: continue\n', `${name} first answer`, `${name} second answer`],
  log_line_ts: [time(seconds), time(seconds + 1), time(seconds + 2)],
});
const parts = { oldest: part('oldest', 0), nearest: part('nearest', 10) };
const head = part('head', 20);
const rollover = '[Context rolled over mid-task — continuing in a fresh session]';
const control = `#rollover-load-${sid}`;
let checks = 0;
let failures = 0;

function check(condition, message) {
  checks++;
  if (!condition) failures++;
  console.log(`${condition ? 'PASS' : 'FAIL'} ${message}`);
}

const browser = await chromium.launch();
async function exercise(width, mode) {
  const context = await browser.newContext({ viewport: { width, height: 900 } });
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const provider = mode.startsWith('handoff') ? 'codex' : 'claude';
    const row = {
      claude_session_id: provider === 'claude' ? 'head' : '',
      provider_session_id: provider === 'codex' ? 'head' : '',
      mc_session_id: sid, provider, turns: 3, rolled_from: ['oldest', 'nearest'],
    };
    const reads = [];
    await page.addInitScript(() => {
      localStorage.setItem('walkthrough_done', '1');
      localStorage.setItem('mc_walkthrough_done', '1');
    });
    await page.route('**/*', route => {
      const { pathname } = new URL(route.request().url());
      const json = body => route.fulfill({ json: body });
      if (pathname === '/') return route.fulfill({ contentType: 'text/html; charset=utf-8', body: index });
      if (assets[pathname]) return route.fulfill({ contentType: assets[pathname][0], body: assets[pathname][1] });
      if (pathname === '/api/projects') return json([{ ...project, id: pid, name: pid, backlog: [], project_path: '/smoke/x' }]);
      if (pathname.endsWith('/mermaid.esm.min.mjs')) return route.fulfill({
        contentType: 'text/javascript', headers: { 'Access-Control-Allow-Origin': '*' },
        body: 'export default { initialize() {} };',
      });
      if (pathname === '/api/local-auth/status') return json({ configured: true });
      if (pathname === '/api/config') return json({});
      if (pathname === `/api/project/${pid}/conversations`) return json([row]);
      const link = pathname.match(/\/transcript\/(oldest|nearest)\/full-buffer$/)?.[1];
      if (link) { reads.push(link); return json(parts[link]); }
      return route.abort();
    });
    await page.goto(origin);
    await page.waitForFunction(() => typeof openProjectModal === 'function' && allProjects.length);
    const buffer = { log_lines: [], log_line_ts: [] };
    function append(lines, times) {
      buffer.log_lines.push(...lines);
      buffer.log_line_ts.push(...times);
    }
    if (mode !== 'reopened') {
      const old = parts.oldest;
      const near = parts.nearest;
      // Live appends use receipt time. Tool steps sit between visible messages.
      append([old.log_lines[0], '[tool: Read]', ...old.log_lines.slice(1), rollover],
        [time(1), time(1), time(2), time(3), time(6)]);
      if (mode === 'trimmed') {
        // The exact words recur, but one occurrence belongs to another turn.
        // Retaining the other two timestamps cannot certify the whole part.
        append(near.log_lines, [time(10), time(57), time(12)]);
      } else {
        append(near.log_lines, near.log_line_ts);
      }
      append([provider === 'codex' ? '[Now on Codex. The conversation so far was carried over.]' : rollover], [time(16)]);
    }
    append(head.log_lines, head.log_line_ts);
    await page.evaluate(async ({ pid, sid, row, buffer, rebuilt }) => {
      const startedAt = '2026-12-25T20:00:00Z';
      const status = 'completed';
      conversationsCache[pid] = [row];
      agentHistory.unshift({ projectId: pid, sessionId: sid, projectName: pid, task: 'rolled chat', status, startedAt });
      agentStatusCache[sid] = { projectId: pid, status, task: 'rolled chat', startedAt, provider: row.provider,
        claudeSessionId: row.claude_session_id, providerSessionId: rebuilt ? '' : row.provider_session_id };
      agentOutputBuffers[sid] = buffer.log_lines;
      agentOutputTimestamps[sid] = buffer.log_line_ts;
      agentServerLines[sid] = buffer.log_lines.length;
      openProjectModal(pid);
      await new Promise(resolve => setTimeout(resolve, 100));
      switchAgentTab(pid, sid);
    }, { pid, sid, row, buffer, rebuilt: mode === 'handoff-reopened' });
    const output = page.locator(`#agent-output-${sid}`);
    await output.waitFor({ state: 'attached' }).catch(async error => {
      throw new Error(`${width}px ${mode}: ${errors.join(', ')} ${JSON.stringify(await page.evaluate(() => ({
        tabs: activeAgentTab, outputs: [...document.querySelectorAll('[id^="agent-output-"]')].map(el => el.id),
        modals: [...openModals.keys()],
      })))} ${error.message}`);
    });
    const label = `${width}px ${mode}`;
    const button = page.locator(control);
    if (mode !== 'reopened') {
      // Wait for the background comparison. On the old code no comparison runs.
      await page.waitForFunction(() => performance.getEntriesByType('resource')
        .filter(r => r.name.endsWith('/full-buffer')).length === 2, null, { timeout: 1200 }).catch(() => {});
      await page.evaluate(sid => window._repaintAgentOutput(sid), sid);
    }
    if (mode === 'open' || provider === 'codex') {
      check(await button.count() === 0 && reads.length === 2, `${label}: complete parts are never offered`);
      const text = await output.innerText();
      check(['oldest', 'nearest'].every(name => text.split(`${name} first answer`).length === 2),
        `${label}: each retained part appears once`);
      if (mode === 'open') {
        await page.evaluate(sid => {
          const i = agentOutputBuffers[sid].indexOf('nearest first answer');
          agentOutputBuffers[sid].splice(i, 1);
          agentOutputTimestamps[sid].splice(i, 1);
          window._repaintAgentOutput(sid);
        }, sid);
        check(await button.count() === 1 && (await button.innerText()).includes('part 1 of 2'),
          `${label}: removing a line makes a previously complete part available again`);
        if (await button.count()) {
          await button.click();
          await page.waitForFunction(sid => document.getElementById(`agent-output-${sid}`).innerText.includes('nearest first answer'), sid);
          const restored = await output.innerText();
          check(restored.indexOf('oldest first answer') < restored.indexOf('nearest first answer'),
            `${label}: the missing line is restored after the already visible older part`);
        }
      }
    } else {
      const expected = mode === 'trimmed' ? 'part 1 of 2' : 'part 2 of 3';
      const present = await button.count();
      check(present && (await button.innerText()).includes(expected), `${label}: ${expected} counts only missing parts`);
      if (mode === 'reopened') check(reads.length === 0, `${label}: reopening only the head keeps history lazy`);
      if (present) {
        await button.click();
        await page.waitForFunction(sid => document.getElementById(`agent-output-${sid}`).innerText.includes('nearest first answer'), sid);
        if (mode === 'reopened') {
          await button.click();
          await button.waitFor({ state: 'detached' });
          const text = await output.innerText();
          check(reads.join(',') === 'nearest,oldest' &&
            text.indexOf('oldest first answer') < text.indexOf('nearest first answer') &&
            text.indexOf('nearest first answer') < text.indexOf('head first answer'), `${label}: both parts load once in order`);
        } else {
          await button.waitFor({ state: 'detached', timeout: 1000 }).catch(() => {});
          check(await button.count() === 0, `${label}: the ambiguous part remains reachable and loads`);
        }
      }
    }
    check(errors.length === 0, `${label}: no uncaught browser errors ${errors.join(', ')}`);
  } finally {
    await context.close();
  }
}

try {
  for (const width of [1440, 390]) {
    for (const mode of ['open', 'reopened', 'trimmed', 'handoff', 'handoff-reopened']) await exercise(width, mode);
  }
  console.log(`${checks - failures}/${checks} checks passed`);
  process.exitCode = failures ? 1 : 0;
} finally {
  await browser.close();
}
