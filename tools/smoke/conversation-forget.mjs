#!/usr/bin/env node
/**
 * Off-the-record chats + "Forget this conversation" (2026-12-01).
 *
 * WHAT THIS PROVES
 * ----------------
 *  1. An off-the-record row from /conversations is LISTED in the rail and
 *     carries the "off the record" tag; an ordinary row does not.
 *  2. Every row has the memory button, and it opens the dialog on what the
 *     SERVER says (POST /memory-state/read, the read the phone app can make),
 *     not on what the row last drew.
 *  3. Forget is two steps: the first click only asks. The POST goes out on
 *     the confirm click, with {"confirm": true}, and the result lists the
 *     notes that were moved and the ones left in place.
 *  4. Undo forget posts to the undo route of the forget id it was given.
 *  5. Escape closes the dialog and not the project modal under it.
 *  6. An off-the-record chat offers "Keep on the record"; a live one has the
 *     button disabled.
 *  7. A chat with no agent-log row: the lines that only its title matches
 *     are LISTED, each with its own Remove button, and a click posts that
 *     one line (file + sha256) to /confirm-line. Nothing else is posted.
 *
 * Real index.html + real static/js|css served verbatim, the API mocked, no
 * server and no network (same harness as conversation-persona-filter.mjs).
 *
 * RUN
 *   cd tools/smoke && node conversation-forget.mjs
 * Exit 0 = all checks pass; 1 = a check failed / harness error.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const ORIGIN = 'http://mc.smoke.test';
const PID = 'smoke_forget';
// Own fixture, not fixtures/projects.json: the rail only draws for a project
// that has a project_path.
const PROJECTS_JSON = JSON.stringify([{
  id: PID, name: 'Forget', status: 'active', domain: 'general', emoji: '🧪',
  description: '', summary: '', current_task: 'Idle', next_action: '',
  blocked: false, blocked_reason: null, activity_log: [], backlog: [],
  project_path: '/smoke/' + PID, last_updated: '2026-12-01T00:00:00Z',
  last_updated_relative: 'today', last_completed: null, live_agent: null,
  display_order: 0, provider: 'claude', use_streaming_agent: true,
}]);
const STATIC = loadStaticJsCss(REPO_ROOT);

const NOW = Date.now() / 1000;
const CONVOS = [
  { session_id: 'csid-private', claude_session_id: 'csid-private', mc_session_id: 'mc-private',
    label: 'the private bittern question', first_user: 'the private bittern question',
    last_user: 'the private bittern question', turns: 4, mtime: NOW - 60, ts_relative: '1m ago',
    status: 'completed', trigger_type: 'manual', source: '', provider: 'claude',
    off_record: true, incognito: true },
  { session_id: 'csid-normal', claude_session_id: 'csid-normal', mc_session_id: 'mc-normal',
    label: 'tune the osprey cache', first_user: 'tune the osprey cache',
    last_user: 'tune the osprey cache', turns: 6, mtime: NOW - 120, ts_relative: '2m ago',
    status: 'completed', trigger_type: 'manual', source: '', provider: 'claude',
    off_record: false, incognito: false },
];
const FORGET_RESULT = {
  ok: true, forget_id: '20261201T120000-abc123', ids: ['csid-normal', 'mc-normal'],
  notes_moved: ['discovery_osprey_cache.md'],
  mixed_notes: [{ file: 'shared_note.md', other_sessions: ['mc-other'] }],
  flagged_log_lines: [], log_lines_removed: 4, fts_rows_removed: 3, pointers_removed: 1,
  artifacts_moved: ['smoke_forget/2026-11-30-osprey-cache-exploration'],
  promoted_review: ['~/.claude/skills/osprey-cache-tuning/SKILL.md'],
  signals_removed: 2, signals_error: '', log_match: 'rows',
};

const CANDIDATES = [
  { file: 'SESSION_LOG.md', sha256: 'a'.repeat(64),
    line: '- [2026-12-01] **Tune the osprey cache** — osprey cache tuned to 40ms' },
  { file: 'SESSION_LOG.md', sha256: 'b'.repeat(64), why: 'rival',
    line: '- [2026-11-30] **Tune the osprey cache** — the run of the day before' },
];

const ok = (m) => console.log('  ✓ ' + m);
let bad = 0;
const fail = (m) => { console.error('  ✗ ' + m); bad++; };
const check = (cond, good, wrong) => (cond ? ok(good) : fail(wrong));

const calls = [];   // {method, path, body}
// The dialog's own read is a POST too; a "write" is any other POST.
const writes = () => calls.filter(c => c.method === 'POST' && !c.path.endsWith('/memory-state/read'));
let forgetVariant = {};   // fields the next /forget answer overrides
const state = { 'csid-private': { off_record: true, incognito: true, live: false },
                'csid-normal': { off_record: false, incognito: false, live: false } };

let browser, exitCode = 1;
try {
  browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1400, height: 900 } });
  const page = await ctx.newPage();
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  await page.route('**/*', (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const json = (obj, status = 200) => route.fulfill({
      status, contentType: 'application/json', body: JSON.stringify(obj) });
    if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
    const hit = STATIC[path];
    if (hit) return route.fulfill({ status: 200, contentType: hit[0], body: hit[1] });
    if (path === '/api/projects') return route.fulfill({ status: 200, contentType: 'application/json', body: PROJECTS_JSON });
    if (path === '/api/config') return json({});
    if (path === '/api/characters') return json([]);
    if (path === '/api/system/heartbeat') return json({ ok: true, started_at: 'boot-1' });
    // The rail fetches /conversations only once /agent/status has answered.
    if (path === `/api/project/${PID}/agent/status`) return json({ sessions: [] });
    if (path === `/api/project/${PID}/agent/log`) return json([]);
    if (path === `/api/project/${PID}/conversations`) return json(CONVOS);
    const m = path.match(new RegExp(`^/api/project/${PID}/conversation/([^/]+)/(memory-state\\/read|forget|keep-on-record)$`));
    if (m) {
      const [, id, action] = m;
      let body = null;
      try { body = req.postDataJSON(); } catch (_) { body = null; }
      calls.push({ method: req.method(), path, body });
      if (action === 'memory-state/read') {
        if (req.method() !== 'POST') return route.abort();
        return json({ ids: [id], registry_readable: true, forgotten: null, ...state[id] });
      }
      if (action === 'forget') return json({ ...FORGET_RESULT, ...forgetVariant });
      return json({ ok: true, ids_unmarked: [id], rows_changed: 1, index_files_released: 1,
                    message: 'On the record. Memory reads it at the next server start; search picks it up at the next index build.' });
    }
    if (path === `/api/project/${PID}/conversations/forgotten/${FORGET_RESULT.forget_id}/confirm-line`) {
      let body = null;
      try { body = req.postDataJSON(); } catch (_) { body = null; }
      calls.push({ method: req.method(), path, body });
      return json({ ...FORGET_RESULT, ...forgetVariant, log_lines_removed: 1,
                    log_candidates: CANDIDATES.filter(c => c.sha256 !== (body || {}).sha256) });
    }
    if (path === `/api/project/${PID}/conversations/forgotten/${FORGET_RESULT.forget_id}/undo`) {
      calls.push({ method: req.method(), path, body: null });
      return json({ ok: true, notes_restored: ['discovery_osprey_cache.md'],
                    files_restored: ['SESSION_LOG.md', 'MEMORY.md'], files_merged: [], note_conflicts: [],
                    still_off_record: true, artifact_conflicts: [] });
    }
    return route.abort();
  });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#projects-col .card', { timeout: 15000 });
  check(pageErrors.length === 0, 'app booted clean, no uncaught exceptions',
        'uncaught page error during boot: ' + pageErrors.join(' | '));

  const bridged = await page.evaluate(() => ['convOffRecordTagHTML', 'convMemoryBtnHTML', 'openConvMemory',
    'convMemoryAskForget', 'convMemoryForget', 'convMemoryUndo', 'convMemoryKeep', 'convMemoryConfirmLine']
    .filter(n => typeof window[n] !== 'function'));
  check(bridged.length === 0, 'conversation-forget.js loaded and bridged',
        'missing bridges: ' + bridged.join(', '));
  if (bridged.length) throw new Error('conversation-forget.js did not load');

  // ── 1. the rail lists the off-the-record chat, tagged ────────────────────
  await page.evaluate((pid) => openProjectModal(pid), PID);
  await page.waitForSelector('.conv-row[data-csid="csid-private"]', { timeout: 15000 });
  const rows = await page.evaluate(() => Object.fromEntries(
    [...document.querySelectorAll('.conv-row[data-csid]')].map(r => [r.dataset.csid, {
      tag: !!r.querySelector('.conv-offrecord-tag'),
      tagText: (r.querySelector('.conv-offrecord-tag') || {}).textContent || '',
      btn: !!r.querySelector('.conv-memory-btn'),
    }])));
  check(rows['csid-private'] && rows['csid-private'].tag && rows['csid-private'].tagText === 'off the record',
        'off-the-record chat is listed in the rail with the "off the record" tag',
        `off-the-record row: ${JSON.stringify(rows['csid-private'])}`);
  check(rows['csid-normal'] && !rows['csid-normal'].tag, 'ordinary chat carries no tag',
        `ordinary row: ${JSON.stringify(rows['csid-normal'])}`);
  check(rows['csid-private']?.btn && rows['csid-normal']?.btn, 'both rows have the memory button',
        'a row is missing the memory button');

  // ── 2 + 3. Forget an ordinary chat: ask first, POST on confirm ───────────
  await page.click('.conv-row[data-csid="csid-normal"] .conv-memory-btn');
  await page.waitForSelector('.convmem-dialog .convmem-choice', { timeout: 5000 });
  const opened = await page.evaluate(() => ({
    lead: document.querySelector('.convmem-lead').textContent,
    keep: [...document.querySelectorAll('.convmem-choice b')].map(b => b.textContent),
  }));
  check(calls.length === 1 && calls[0].method === 'POST' && calls[0].path.endsWith('/csid-normal/memory-state/read'),
        'dialog asked the server for the memory state with a POST', `calls: ${JSON.stringify(calls)}`);
  check(opened.lead.startsWith('On the record') && !opened.keep.includes('Keep on the record'),
        'on-the-record chat: Forget offered, no "Keep on the record"', `dialog: ${JSON.stringify(opened)}`);

  await page.click('.convmem-dialog .convmem-danger');
  await page.waitForFunction(() => /Forget this conversation\?/.test(
    document.querySelector('.convmem-lead')?.textContent || ''), null, { timeout: 5000 });
  check(writes().length === 0, 'first Forget click only asks: nothing was written',
        'a POST went out before the confirm step');

  await page.click('.convmem-dialog .convmem-danger');
  await page.waitForFunction(() => /^Forgotten/.test(
    document.querySelector('.convmem-lead')?.textContent || ''), null, { timeout: 5000 });
  const post = writes()[0];
  check(post && post.path.endsWith('/csid-normal/forget') && post.body && post.body.confirm === true,
        'confirm click posted /forget with {"confirm": true}', `POST: ${JSON.stringify(post)}`);
  const result = await page.evaluate(() => document.querySelector('.convmem-body').textContent);
  check(result.includes('discovery_osprey_cache.md') && result.includes('shared_note.md')
        && /4 session-log lines removed/.test(result) && /1 note moved out of memory/.test(result),
        'result lists the note moved, the mixed-provenance note left in place, and the counts',
        'result text: ' + result.replace(/\s+/g, ' '));
  check(result.includes('2026-11-30-osprey-cache-exploration') && /1 learned item moved out/.test(result)
        && /Review manually/.test(result) && result.includes('osprey-cache-tuning/SKILL.md'),
        'result lists the Distiller artifact moved and the installed skill to review manually',
        'result text: ' + result.replace(/\s+/g, ' '));
  check(/2 learning signals moved out/.test(result) && !/could not be matched/.test(result),
        'result counts the learning signals moved, and shows no "could not be matched" notice',
        'result text: ' + result.replace(/\s+/g, ' '));

  // ── 4. Undo forget ───────────────────────────────────────────────────────
  await page.click('.convmem-dialog .convmem-actions .convmem-btn:not(.convmem-primary)');
  await page.waitForFunction(() => /^Restored/.test(
    document.querySelector('.convmem-lead')?.textContent || ''), null, { timeout: 5000 });
  check(calls.some(c => c.method === 'POST' && c.path.endsWith(`/forgotten/${FORGET_RESULT.forget_id}/undo`)),
        'Undo forget posted to the undo route of that forget id', `calls: ${JSON.stringify(calls.map(c => c.path))}`);
  const undoLead = await page.evaluate(() => document.querySelector('.convmem-lead').textContent);
  check(/still off the record/.test(undoLead), 'undo of a chat that was off the record before says it still is',
        'undo lead: ' + undoLead);
  await page.keyboard.press('Escape');
  check(await page.evaluate(() => !document.querySelector('.convmem-overlay')), 'Escape closes the dialog',
        'dialog still open after Escape');
  check(await page.evaluate(() => !!document.querySelector('.conv-row[data-csid="csid-private"]')),
        'Escape closed the dialog only: the project modal and its rail are still open',
        'Escape also closed the project modal underneath the dialog');

  // ── 5. A chat with no agent-log row left: the result says its lines were not matched ─
  forgetVariant = { log_match: 'unmatched', log_lines_removed: 0, signals_removed: 0,
                    signals_unchecked: 3, log_candidates: CANDIDATES,
                    // The same line flagged AND listed: shown once, with its button.
                    flagged_log_lines: [{ file: 'SESSION_LOG.md', line: CANDIDATES[1].line }] };
  await page.click('.conv-row[data-csid="csid-normal"] .conv-memory-btn');
  await page.waitForSelector('.convmem-dialog .convmem-choice', { timeout: 5000 });
  await page.click('.convmem-dialog .convmem-danger');
  await page.waitForFunction(() => /Forget this conversation\?/.test(
    document.querySelector('.convmem-lead')?.textContent || ''), null, { timeout: 5000 });
  const help = await page.evaluate(() => document.querySelector('.convmem-body').textContent);
  check(/Chats on other engines whose record is gone cannot be checked/.test(help),
        'the Forget question states the limit: chats on other engines whose record is gone cannot be checked',
        'help: ' + help.replace(/\s+/g, ' '));
  await page.click('.convmem-dialog .convmem-danger');
  await page.waitForFunction(() => /^Forgotten/.test(
    document.querySelector('.convmem-lead')?.textContent || ''), null, { timeout: 5000 });
  const unmatched = await page.evaluate(() => ({
    warn: document.querySelector('.convmem-body .convmem-warn')?.textContent || '',
    body: document.querySelector('.convmem-body').textContent }));
  check(/could not be matched to it/.test(unmatched.warn) && /0 session-log lines removed/.test(unmatched.body)
        && !/learning signals? moved out/.test(unmatched.body),
        'no agent-log row: the result warns that its session-log lines could not be matched',
        'result: ' + JSON.stringify(unmatched).replace(/\s+/g, ' '));
  check(/3 stored learning signals carry no conversation id/.test(unmatched.body),
        'the result says how many learning signals could not be checked',
        'result: ' + unmatched.body.replace(/\s+/g, ' '));

  // ── 7. The title-only lines are listed; one click removes one line ───────
  const listed = await page.evaluate(() => ({
    title: document.querySelector('.convmem-candidates .convmem-list-title')?.textContent || '',
    lines: [...document.querySelectorAll('.convmem-candidates li span')].map(s => s.textContent),
    buttons: document.querySelectorAll('.convmem-candidates li button').length }));
  check(/^Unmatched, needs a person/.test(listed.title) && listed.lines.length === 2 && listed.buttons === 2
        && listed.lines[1].includes('the run of the day before'),
        'the lines only its title matches are listed, each with its own Remove button',
        'candidates: ' + JSON.stringify(listed));
  const reasons = await page.evaluate(() => ({
    why: [...document.querySelectorAll('.convmem-candidates li')].map(
      li => li.querySelector('.convmem-why')?.textContent || ''),
    shown: document.querySelector('.convmem-body').textContent.split('the run of the day before').length - 1 }));
  check(reasons.why[0] === '' && /Another conversation has this title/.test(reasons.why[1])
        && reasons.shown === 1,
        'a line another conversation could have written says so, and is listed once (not again as "left in place")',
        'reasons: ' + JSON.stringify(reasons));
  const postsBefore = calls.filter(c => c.method === 'POST').length;
  await page.click('.convmem-candidates li:first-child button');
  await page.waitForFunction(() => document.querySelectorAll('.convmem-candidates li').length === 1,
                             null, { timeout: 5000 });
  const confirms = calls.filter(c => c.path.endsWith('/confirm-line'));
  check(confirms.length === 1 && confirms[0].method === 'POST'
        && confirms[0].body.file === 'SESSION_LOG.md' && confirms[0].body.sha256 === 'a'.repeat(64)
        && calls.filter(c => c.method === 'POST').length === postsBefore + 1,
        'Remove posted that one line (file + sha256) to /confirm-line, and nothing else',
        'calls: ' + JSON.stringify(confirms));
  const afterConfirm = await page.evaluate(() => document.querySelector('.convmem-body').textContent);
  check(/1 session-log line removed/.test(afterConfirm) && afterConfirm.includes('the run of the day before')
        && !afterConfirm.includes('osprey cache tuned to 40ms'),
        'after the click the count is 1 and the other line is still listed, not removed',
        'result: ' + afterConfirm.replace(/\s+/g, ' '));
  forgetVariant = {};
  await page.keyboard.press('Escape');

  // ── 8. Reopened on a forgotten chat: the same notices are shown again ────
  state['csid-normal'].forgotten = { ...FORGET_RESULT, log_match: 'unmatched', log_lines_removed: 0,
                                     signals_unchecked: 3, log_candidates: CANDIDATES };
  await page.click('.conv-row[data-csid="csid-normal"] .conv-memory-btn');
  await page.waitForFunction(() => /was forgotten/.test(
    document.querySelector('.convmem-lead')?.textContent || ''), null, { timeout: 5000 });
  const reopened = await page.evaluate(() => ({
    body: document.querySelector('.convmem-body').textContent,
    candidates: document.querySelectorAll('.convmem-candidates li').length }));
  check(/could not be matched to it/.test(reopened.body)
        && /3 stored learning signals carry no conversation id/.test(reopened.body)
        && reopened.candidates === 2,
        'reopened on a forgotten chat: the unmatched warning, the unchecked-signals count and the candidates are all shown',
        'reopened: ' + JSON.stringify(reopened).replace(/\s+/g, ' '));
  state['csid-normal'].forgotten = null;
  await page.keyboard.press('Escape');

  // ── 6. Keep on the record: offered when off the record, disabled when live ─
  state['csid-private'].live = true;
  await page.click('.conv-row[data-csid="csid-private"] .conv-memory-btn');
  await page.waitForSelector('.convmem-dialog .convmem-choice', { timeout: 5000 });
  const liveKeep = await page.evaluate(() => {
    const btn = [...document.querySelectorAll('.convmem-choice')].find(
      c => c.querySelector('b').textContent === 'Keep on the record')?.querySelector('button');
    return btn ? { disabled: btn.disabled } : null;
  });
  check(liveKeep && liveKeep.disabled === true, 'live off-the-record chat: Keep is offered but disabled',
        `live Keep button: ${JSON.stringify(liveKeep)}`);
  await page.keyboard.press('Escape');

  state['csid-private'].live = false;
  await page.click('.conv-row[data-csid="csid-private"] .conv-memory-btn');
  await page.waitForSelector('.convmem-dialog .convmem-choice', { timeout: 5000 });
  await page.evaluate(() => [...document.querySelectorAll('.convmem-choice')].find(
    c => c.querySelector('b').textContent === 'Keep on the record').querySelector('button').click());
  await page.waitForFunction(() => /^On the record\.$/.test(
    document.querySelector('.convmem-lead')?.textContent || ''), null, { timeout: 5000 });
  check(calls.some(c => c.method === 'POST' && c.path.endsWith('/csid-private/keep-on-record')),
        'Keep posted /keep-on-record for the off-the-record chat', `calls: ${JSON.stringify(calls.map(c => c.path))}`);

  // The project modal lazy-loads mermaid from a CDN, which this hermetic
  // harness aborts like every other outside request. That one is not ours.
  const ours = pageErrors.filter(e => !/cdn\.jsdelivr\.net/.test(e));
  check(ours.length === 0, 'no uncaught exceptions across the whole flow',
        'uncaught page error: ' + ours.join(' | '));
  exitCode = bad === 0 ? 0 : 1;
  console.log(bad === 0 ? '\n✅ PASS — off-the-record tag, Forget, Undo and Keep behave.' : `\n❌ FAIL — ${bad} check(s) failed.`);
} catch (err) {
  console.error('❌ harness error:', err && err.stack ? err.stack : err);
  exitCode = 1;
} finally {
  if (browser) await browser.close().catch(() => {});
  process.exit(exitCode);
}
