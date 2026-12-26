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
const time = (seconds) => new Date(Date.UTC(2026, 11, 25, 20, 0) + 1000 * seconds).toISOString();
const part = (name, seconds) => ({
  log_lines: ['\n> Ron: continue\n', `${name} first answer`, `${name} second answer`],
  log_line_ts: [time(seconds), time(seconds + 1), time(seconds + 2)],
});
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
    const parts = { oldest: part('oldest', 0), nearest: part('nearest', mode === 'late-user' ? 16.6 : 10) };
    const near = parts.nearest;
    if (mode === 'trimmed') near.log_line_ts[2] = time(13);
    if (mode === 'prefixed-user' || mode === 'missing-user') {
      near.log_lines.splice(2, 0, '\n> Ron: server notice\nplease continue\n');
      near.log_line_ts.splice(2, 0, time(11.5));
    }
    if (mode === 'untimed-marker') {
      near.log_lines.splice(2, 0, '[stop-hook-redo:length]');
      near.log_line_ts.splice(2, 0, null);
    }
    if (mode === 'rolled-prompt') {
      near.log_lines.push('\n> Ron: one more thing\n');
      near.log_line_ts.push(time(14));
    }
    if (mode === 'reused-run') parts.oldest = near;
    const stopsEarly = ['trimmed', 'missing-user', 'boundary'].includes(mode);
    const complete = ['open', 'late-user', 'prefixed-user', 'untimed-marker', 'rolled-prompt'].includes(mode) || provider === 'codex';
    const row = {
      claude_session_id: provider === 'claude' ? 'head' : '',
      provider_session_id: provider === 'codex' ? 'head' : '',
      mc_session_id: sid, provider, turns: 3, rolled_from: ['oldest', 'nearest'],
    };
    const reads = [];
    await page.addInitScript(() => {
      localStorage.setItem('walkthrough_done', '1');
      localStorage.setItem('mc_walkthrough_done', '1');
      window.smokeTranscriptReads = 0;
      const fetch = window.fetch.bind(window);
      window.fetch = async (...args) => {
        const response = await fetch(...args);
        if (response.url.endsWith('/full-buffer')) {
          const json = response.json.bind(response);
          response.json = async () => {
            const body = await json();
            window.smokeTranscriptReads++;
            return body;
          };
        }
        return response;
      };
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
      if (mode !== 'reused-run') {
        const old = parts.oldest;
        append([old.log_lines[0], '[tool: Read]', ...old.log_lines.slice(1), rollover],
          [time(1), time(1), time(2), time(3), time(6)]);
      }
      const shownLines = [...near.log_lines];
      const shownTimes = [...near.log_line_ts];
      // User sends keep their original text and time. The CLI's copy can
      // include injected notices and records when the input was read.
      shownTimes[0] = time(mode === 'untimed-marker' ? 7.6 : 10);
      if (mode === 'prefixed-user') {
        shownLines.splice(2, 1, 'Live-only progress update', '\n> Ron: please continue\n');
        shownTimes.splice(2, 1, time(11.2), time(11.4));
      }
      if (mode === 'missing-user') {
        // Two prompts are present, but both are before the first reply.
        shownLines.splice(1, 2, shownLines[2], shownLines[1]);
        shownTimes.splice(1, 2, time(10.5), time(11));
      }
      if (mode === 'trimmed') shownTimes[1] = time(12.2);
      if (mode === 'boundary') {
        shownLines.splice(2, 0, rollover);
        shownTimes.splice(2, 0, null);
      }
      // The rollover wrote this part's first prompt, so the chat never showed it.
      if (mode === 'rolled-prompt') {
        shownLines[0] = '[Session context is 190k tokens — starting fresh]';
        shownLines.splice(3, 0, 'Live-only notice after the last reply');
        shownTimes.splice(3, 0, time(12.5));
      }
      append(shownLines, shownTimes);
      append([provider === 'codex' ? '[Now on Codex. The conversation so far was carried over.]' : rollover], [time(19)]);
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
      await page.waitForFunction(count => window.smokeTranscriptReads >= count, stopsEarly ? 1 : 2, { timeout: 3000 })
        .catch(error => { throw new Error(`${label}: ${reads.join(',')} ${errors.join(', ')} ${error.message}`); });
      await page.evaluate(sid => window._repaintAgentOutput(sid), sid);
    }
    if (complete) {
      check(await button.count() === 0, `${label}: complete parts are never offered`);
      check(reads.join(',') === 'nearest,oldest', `${label}: checks nearest part first`);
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
      const expected = 'part 2 of 3';
      await button.waitFor({ state: 'attached', timeout: 1000 }).catch(() => {});
      const present = await button.count();
      check(present && (await button.innerText()).includes(expected), `${label}: ${expected} stays available`);
      if (mode === 'reopened') check(reads.length === 0, `${label}: reopening only the head keeps history lazy`);
      if (stopsEarly) check(reads.join(',') === 'nearest', `${label}: stops checking at the first unproven part`);
      if (present) {
        await button.click();
        const showsNext = button.filter({ hasText: 'part 1 of 3' });
        await showsNext.waitFor({ state: 'attached', timeout: 1000 }).catch(() => {});
        if (mode === 'reopened') {
          await button.click();
          await button.waitFor({ state: 'detached' });
          const text = await output.innerText();
          check(reads.join(',') === 'nearest,oldest' &&
            text.indexOf('oldest first answer') < text.indexOf('nearest first answer') &&
            text.indexOf('nearest first answer') < text.indexOf('head first answer'), `${label}: both parts load once in order`);
        } else {
          check(await showsNext.count() === 1, `${label}: the nearest unproven part loads and the older part remains available`);
          if (await showsNext.count()) {
            await showsNext.click();
            await button.waitFor({ state: 'detached' });
            check(reads.includes('oldest'), `${label}: the older part loads on demand`);
          }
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
    for (const mode of ['open', 'reopened', 'trimmed', 'handoff', 'handoff-reopened', 'late-user', 'prefixed-user',
      'untimed-marker', 'rolled-prompt', 'missing-user', 'boundary', 'reused-run']) await exercise(width, mode);
  }
  console.log(`${checks - failures}/${checks} checks passed`);
  process.exitCode = failures ? 1 : 0;
} finally {
  await browser.close();
}
