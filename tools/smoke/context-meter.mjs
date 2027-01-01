#!/usr/bin/env node
// MC-1226. Render the real chat header from status and drive its EventSource handler.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const html = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root, { lazyDesk: true });
const shots = resolve(root, '_scratch/mc-1226');
const pid = 'meter-project';
const project = {
  id: pid, name: 'Context meter', status: 'active', domain: 'general',
  project_path: '/smoke/context-meter', current_task: '', activity_log: [], backlog: [],
  provider: 'claude', use_streaming_agent: true,
};
const statusPath = `/api/project/${pid}/agent/status`;
const conversationsPath = `/api/project/${pid}/conversations`;

async function run(browser, width) {
  const context = await browser.newContext({ viewport: { width, height: 900 }, locale: 'en-US' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const claude = {
    session_id: 'meter-claude', claude_session_id: 'native-claude', status: 'running',
    task: 'Draft a project outline', provider: 'claude', model: 'claude-sonnet-5-5',
    log_lines: ['> User: Draft a project outline.', 'I have a first draft.'],
    usage: { input_tokens: 2500, output_tokens: 650 }, num_turns: 2,
    context_tokens: 175_000, context_window: 200_000,
    context_rollover_limit: 210_000, context_rollover_source: 'computed',
  };
  const codex = {
    session_id: 'meter-codex', provider_session_id: 'native-codex', status: 'running',
    task: 'Review the outline', provider: 'codex', log_lines: ['> User: Review the outline.'],
    context_tokens: 55_000, context_rollover_limit: 200_000, context_rollover_source: 'base',
  };

  try {
    await page.addInitScript(() => {
      localStorage.setItem('walkthrough_done', '1');
      window.EventSource = class {
        constructor(url) { this.url = url; }
        close() {}
      };
    });
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      const path = url.pathname;
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: html });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      if (path === '/api/projects') return route.fulfill({ json: [project] });
      if (path === '/api/config') return route.fulfill({ json: { context_rollover_tokens: 300_000 } });
      if (path === '/api/characters') return route.fulfill({ json: [] });
      if (path === statusPath) return route.fulfill({ json: { sessions: [claude, codex] } });
      if (path === conversationsPath) return route.fulfill({ json: [claude, codex].map(row => ({
        mc_session_id: row.session_id, claude_session_id: row.claude_session_id,
        provider_session_id: row.provider_session_id, provider: row.provider,
        label: row.task, live: true, status: row.status, turns: 1,
      })) });
      if (url.hostname === 'cdn.jsdelivr.net' && path.includes('/mermaid@')) {
        return route.fulfill({ contentType: 'text/javascript', body: 'export default {initialize(){},async run(){}};' });
      }
      return route.abort();
    });
    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(async ({ projectId, sid, nativeId }) => {
      await fetchAgentStatus(projectId);
      openProjectModal(projectId);
      await openConversation(projectId, nativeId, sid, true, true);
      if (!agentEventSources[sid]) connectAgentStream(projectId, sid);
    }, { projectId: pid, sid: claude.session_id, nativeId: claude.claude_session_id });
    if (width <= 960) {
      await page.getByRole('button', { name: 'Show the full header' }).click();
    }

    const selector = sid => `#session-metrics-${sid} .ctx-counter`;
    async function check(sid, text, title, heat = '') {
      const sel = selector(sid);
      const meter = page.locator(sel);
      await meter.waitFor({ state: 'visible', timeout: 5000 });
      await page.waitForFunction(({ sel, text }) => document.querySelector(sel)?.textContent === text,
        { sel, text }, { timeout: 5000 });
      assert.match(await meter.getAttribute('title'), title);
      assert.equal(await meter.getAttribute('class'), `ctx-counter${heat ? ' ' + heat : ''}`);
      const box = await meter.boundingBox();
      assert.ok(box.x >= 0 && box.x + box.width <= width, 'meter fits within the viewport');
    }

    async function emit(fields, type = 'context') {
      Object.assign(claude, fields);
      await page.evaluate(({ sid, msg }) => {
        agentEventSources[sid].onmessage({ data: JSON.stringify(msg) });
      }, { sid: claude.session_id, msg: { type, ...claude } });
    }

    const sid = claude.session_id;
    await check(sid, '175k / 210k', /210,000 tokens.*Calculated from/, 'ctx-warn');
    assert.equal(await page.locator(`#session-metrics-${sid} .token-badge-detail`).first().isVisible(), width > 960);
    await page.screenshot({ path: resolve(shots, `meter-${width}.png`) });

    await emit({ context_rollover_limit: 170_000, context_rollover_source: 'base',
      context_rollover_guard: 'fresh_floor' });
    await check(sid, '175k / 170k', /170,000 tokens.*base setting.*leave room/, 'ctx-hot');
    await emit({ context_rollover_limit: 0, context_rollover_source: 'disabled',
      context_rollover_guard: null });
    await check(sid, '175k', /Token-based rollover is off/);
    await emit({ context_rollover_limit: undefined, context_rollover_source: undefined });
    await check(sid, '175k', /Rollover limit unavailable/);
    await emit({ context_tokens: null, context_rollover_limit: null, context_rollover_source: null });
    await check(sid, '—', /Context size not yet reported/);
    await emit({ status: 'idle', context_tokens: 90_000, context_rollover_limit: 180_000,
      context_rollover_source: 'override' }, 'turn_complete');
    await check(sid, '90k / 180k', /configured override/);

    await page.evaluate(async ({ projectId, sid }) => {
      await openConversation(projectId, '', sid, true, true);
    }, { projectId: pid, sid: codex.session_id });
    await check(codex.session_id, '55k / 200k', /base setting/);
    assert.deepEqual(errors.filter(message => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(message)), []);
    console.log(`PASS ${width}px: computed, base, disabled, missing, rollover reset, turn completion, Codex`);
  } finally {
    await context.close();
  }
}

mkdirSync(shots, { recursive: true });
const browser = await chromium.launch();
try {
  await run(browser, 1440);
  await run(browser, 390);
} finally {
  await browser.close();
}
