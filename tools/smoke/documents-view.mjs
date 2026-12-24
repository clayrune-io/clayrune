#!/usr/bin/env node
/**
 * Documents tab: the two lists, what a row opens, and a failed request
 * (static/js/documents-view.js, MC-1302).
 *
 * Hermetic (route interception, no server). Per viewport (1440 and 390):
 *   - the default list is the default request; the "All agent files" switch is
 *     off, turning it on asks for ?view=all and search follows it
 *   - a presented row shows its label and a chat link that opens that chat
 *   - markdown opens in the document reader, text in the file viewer, a .docx
 *     goes through /api/serve-file
 *   - a failed first load says so with Retry, never "No documents"
 *   - an empty list still offers the switch
 *   - no horizontal overflow
 *
 * Screenshots go to _scratch/docs-view-shots/ (gitignored).
 *
 * RUN: node documents-view.mjs
 */
import { readFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const SHOTS = resolve(REPO_ROOT, '_scratch', 'docs-view-shots');
mkdirSync(SHOTS, { recursive: true });
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const STATIC_MAP = loadStaticJsCss(REPO_ROOT);
const ORIGIN = 'http://mc.smoke.test';
const PID = 'smoke_docview';

const PROJECT = {
  id: PID, name: 'Docs View Smoke', status: 'active', domain: 'general', emoji: '🧪',
  description: 'Fixture project for the Documents-tab view smoke.', summary: '',
  current_task: 'Idle', next_action: '', blocked: false, blocked_reason: null,
  activity_log: [], backlog: [], project_path: '/tmp/smoke-docview',
  last_updated: '2026-10-05T00:00:00Z', last_updated_relative: 'today', last_completed: null,
  live_agent: null, display_order: 0, provider: 'claude', use_streaming_agent: true,
  distiller_mode: 'proposed', distiller_min_recurrence: 3, distiller_max_topics_per_session: 3,
  distiller_max_preferences_per_session: 3, distiller_max_explorations_per_session: 3,
  distiller_min_turns: 5, distiller_skip_errors: true,
};
const row = (name, extra) => ({
  path: `/tmp/smoke-docview/docs/${name}`, filename: name, location: `docs/${name}`,
  title: name.replace(/\.\w+$/, ''), kind: 'doc', ts_relative: '2m ago', task: '', deletable: false,
  session_id: 'aaaabbbbcccc', conversation_id: '11111111-2222-3333-4444-555555555555', ...extra,
});
const PRESENTED = [
  row('MOVIE_STORYBOARD.md', { title: 'Movie 3 storyboard with a long label that has to wrap on a phone' }),
  row('notes.txt'),
  row('brief.docx'),
];
const ALL = [row('SCRATCH_SPEC.md', { conversation_id: undefined, session_id: 'csid-written', unmerged: true })];

const ok = (m) => console.log('  ✓ ' + m);
let bad = 0;
const fail = (m) => { console.error('  ✗ ' + m); bad++; };
const check = (c, g, b) => (c ? ok(g) : fail(b));

async function runAtViewport(browser, width, height, label) {
  console.log(`\n-- ${label} (${width}x${height}) --`);
  const ctx = await browser.newContext({ viewport: { width, height } });
  const seen = [];
  let mode = 'fail';        // 'fail' | 'ok' | 'empty'
  try {
    const page = await ctx.newPage();
    const pageErrors = [];
    page.on('pageerror', (e) => { const m = e.message || String(e); if (!/dynamically imported module/.test(m)) pageErrors.push(m); });
    await ctx.route('**/*', (route) => {
      const u = new URL(route.request().url());
      const p = u.pathname;
      const json = (b, s = 200) => route.fulfill({ status: s, contentType: 'application/json', body: JSON.stringify(b) });
      if (p === '/' || p === '/index.html')
        return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
      if (STATIC_MAP[p]) return route.fulfill({ status: 200, contentType: STATIC_MAP[p][0], body: STATIC_MAP[p][1] });
      if (p === '/api/projects') return json([PROJECT]);
      if (p === '/api/config') return json({});
      if (p === `/api/project/${PID}/backlog`) return json([]);
      if (p === `/api/project/${PID}/agent/status`) return json({ sessions: [] });
      if (p === `/api/project/${PID}/terminal/status`) return json({ sessions: [] });
      if (p === `/api/project/${PID}/social/queue`) return json([]);
      if (p.startsWith(`/api/project/${PID}/documents`)) {
        seen.push(p.slice(`/api/project/${PID}`.length) + u.search);
        if (mode === 'fail') return json({ error: 'boom' }, 500);
        if (p.endsWith('/search')) return json([]);
        if (mode === 'empty') return json([]);
        return json(u.searchParams.get('view') === 'all' ? ALL : PRESENTED);
      }
      if (p === '/api/document-file') { seen.push('read'); return json({ content: '# Storyboard\n\nScene one.' }); }
      if (p === '/api/serve-file') {
        seen.push('serve-file ' + u.search);
        return route.fulfill({ status: 200, contentType: 'text/plain', body: 'plain text body' });
      }
      return route.abort();
    });
    const cards = '.modal-tab-content.active .plan-history-card';
    const list = `#documents-list-${PID}`;
    const box = page.locator('.modal-tab-content.active .documents-view-switch input');
    await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 20000 });
    await page.evaluate((pid) => window.openProjectModal(pid), PID);
    await page.waitForTimeout(600);
    await page.evaluate((pid) => window.switchModalTab(pid, 'documents'), PID);

    await page.waitForSelector('.documents-load-error', { timeout: 5000 });
    const failedText = await page.locator(list).innerText();
    check(/Could not load/.test(failedText) && !/No documents/.test(failedText),
      'a failed load says so, not "No documents"', `failed text: ${failedText}`);
    await page.screenshot({ path: resolve(SHOTS, `failed-${width}.png`) });
    mode = 'ok';
    await page.locator('.documents-load-error button').click();
    await page.waitForSelector(cards, { timeout: 5000 });
    ok('Retry loads the list');

    check(await box.count() === 1 && !(await box.isChecked()), '"All agent files" switch is there and off', 'switch missing or on');
    check(await page.locator(cards).count() === 3, 'default list shows the presented rows', 'wrong default rows');
    const title = await page.locator(`${cards} .plan-history-title`).first().innerText();
    check(title.includes('Movie 3 storyboard'), 'row shows the label', `title: ${title}`);
    const overflow = await page.evaluate((sel) => {
      const c = document.querySelector(sel);
      const sb = c.closest('.modal-scroll-body') || c.closest('.modal-tab-content');
      return { sw: sb.scrollWidth, cw: sb.clientWidth, right: c.getBoundingClientRect().right, vw: window.innerWidth };
    }, cards);
    check(overflow.sw <= overflow.cw + 1 && overflow.right <= overflow.vw, 'no horizontal overflow', `overflow ${JSON.stringify(overflow)}`);
    await page.screenshot({ path: resolve(SHOTS, `list-${width}.png`) });

    await page.locator(`${cards} .plan-card-body`).first().click();
    await page.waitForSelector('.plan-viewer-content', { timeout: 5000 });
    ok('markdown opens in the document reader');
    await page.evaluate(() => document.querySelectorAll('.modal-window[data-modal-id^="__planhistory_"]')
      .forEach((m) => window.closeModalById(m.dataset.modalId)));
    await page.waitForTimeout(200);

    await page.locator(`${cards} .plan-card-body`).nth(1).click();
    await page.waitForSelector('.file-viewer-body pre', { timeout: 5000 });
    ok('a text file opens in the file viewer');
    await page.evaluate(() => document.querySelectorAll('.modal-window[data-modal-id^="__file_viewer_"]')
      .forEach((m) => window.closeModalById(m.dataset.modalId)));
    await page.waitForTimeout(200);

    const popup = ctx.waitForEvent('page', { timeout: 5000 }).catch(() => null);
    await page.locator(`${cards} .plan-card-body`).nth(2).click();
    const opened = await popup;
    await page.waitForTimeout(500);
    check(seen.some((s) => s.startsWith('serve-file') && s.includes('brief.docx') && !s.includes('inline')),
      'a .docx goes through the file link route as a download', `requests: ${JSON.stringify(seen)}`);
    if (opened && !opened.isClosed()) await opened.close().catch(() => {});

    await page.evaluate(() => {
      window.__chat = null;
      window.openConversation = (...a) => { window.__chat = a; };
    });
    await page.locator(`${cards} .doc-chat-link`).first().click();
    const chat = await page.evaluate(() => window.__chat);
    check(chat && chat[1] === PRESENTED[0].conversation_id && chat[2] === 'aaaabbbbcccc',
      'the chat link opens that chat', `openConversation args: ${JSON.stringify(chat)}`);
    await page.evaluate((pid) => window.switchModalTab(pid, 'documents'), PID);
    await page.waitForSelector(cards, { timeout: 5000 });

    await box.check();
    await page.waitForFunction((sel) => /SCRATCH_SPEC/.test(document.querySelector(sel)?.innerText || ''), list, { timeout: 5000 });
    check(seen.includes('/documents?view=all'), 'the switch asks for ?view=all', `requests: ${JSON.stringify(seen)}`);
    check(await page.locator(`${cards} .doc-unmerged-badge`).count() === 1, 'a worktree-only file is labelled NOT MERGED', 'no badge');
    await page.screenshot({ path: resolve(SHOTS, `all-${width}.png`) });
    await page.locator('.modal-tab-content.active .doc-search-input').fill('scratch');
    await page.waitForSelector('.doc-search-note', { timeout: 5000 });
    await page.waitForTimeout(600);
    check(seen.some((s) => s.startsWith('/documents/search?q=scratch') && s.includes('view=all')),
      'search covers the showing list', `requests: ${JSON.stringify(seen)}`);
    await box.uncheck();
    await page.waitForTimeout(600);
    check(seen.filter((s) => s.startsWith('/documents/search?q=scratch')).at(-1)?.includes('view=all') === false,
      'switching lists re-runs the search on the new one', `requests: ${JSON.stringify(seen)}`);
    await page.locator('.modal-tab-content.active .doc-search-input').fill('');

    mode = 'empty';
    await page.evaluate((pid) => window.loadProjectDocuments(pid), PID);
    await page.waitForFunction((sel) => /No documents yet/.test(document.querySelector(sel)?.innerText || ''), list, { timeout: 5000 });
    check(await box.isVisible(), 'an empty list still offers the switch', 'switch gone on an empty list');
    check(pageErrors.length === 0, 'no uncaught JS errors', 'uncaught: ' + pageErrors.join(' | '));
  } finally {
    await ctx.close();
  }
}

const browser = await chromium.launch();
try {
  await runAtViewport(browser, 1440, 900, 'desktop');
  await runAtViewport(browser, 390, 844, 'mobile');
} finally {
  await browser.close();
}
console.log(bad ? `\nFAILED (${bad})` : '\nALL PASS');
process.exit(bad ? 1 : 0);
