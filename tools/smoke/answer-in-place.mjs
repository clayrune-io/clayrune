#!/usr/bin/env node
/**
 * Answer in place — answer a waiting agent's question / approve its plan from
 * the overview (Waiting-on-you on desktop and phone, and the Floor).
 *
 * Stubs the whole server (page.route). What this pins:
 *   - the body POSTed to /agent/followup is byte-identical to what the CHAT's
 *     own fallback path posts for the same answer (+ the overview-only `expect`)
 *   - a click on a card control never reaches the row/figure (no chat opens)
 *   - a poll re-render keeps a half-typed answer and its focus
 *   - 409 stale -> "Already answered", 502 not-delivered -> error, inputs restored
 *   - plan: Approve exists only after the plan text has loaded (decision D4)
 *   - phone viewport: the body carries client:"mobile", like the chat's
 *   - the Floor renders the same card under an asking figure
 *
 * RUN: cd tools/smoke && node answer-in-place.mjs
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const PROJECTS_JSON = readFileSync(resolve(__dirname, 'fixtures', 'projects.json'), 'utf8');
const ORIGIN = 'http://mc.smoke.test';
const STATIC = loadStaticJsCss(REPO_ROOT);
const SHOTS = process.env.AIP_SHOTS || '';

// Golden literal: what the chat has always sent for one answered question.
// Written out by hand, NOT built with the shared helper, so a change to the
// helper's output cannot pass by agreeing with itself.
const GOLDEN = 'I answered your AskUserQuestion through the Clayrune UI. The values below are my '
  + 'chosen responses — proceed with the task using them. Do NOT re-ask these questions.\n\n'
  + 'Q: Which database?\nA: Postgres';
const PLAN_TEXT = '# Plan\n1. Add the table\n2. Write the migration\n3. Backfill';

function entries(planId = 'pidB1') {
  return [
    { project_id: 'smoke_alpha', session_id: 'sidA', kind: 'question', question_id: 'qa', pending_count: 1, trimmed: false,
      questions: [{ header: 'DB', question: 'Which database?', multiSelect: false,
        options: [{ label: 'Postgres', description: '' }, { label: 'SQLite', description: '' }] }] },
    { project_id: 'smoke_beta', session_id: 'sidB', kind: 'plan', has_plan_file: true, plan_id: planId },
    { project_id: 'smoke_gamma', session_id: 'sidC', kind: 'question', question_id: 'qc', pending_count: 1, trimmed: false,
      questions: [{ header: 'Pick', question: 'Which areas?', multiSelect: true,
        options: [{ label: 'API', description: 'the routes' }, { label: 'UI', description: 'the pages' }] }] },
  ];
}

function projects() {
  const base = JSON.parse(PROJECTS_JSON);
  const mk = (id, name, reason) => ({ ...base[0], id, name, project_path: '/smoke/' + id,
    live_agent: { state: 'idle', reason, task: 'x' } });
  return [mk('smoke_alpha', 'Alpha', 'question'), mk('smoke_beta', 'Beta', 'plan'), mk('smoke_gamma', 'Gamma', 'question')];
}

async function runOnce(viewport, label) {
  console.log(`\n-- ${label} (${viewport.width}x${viewport.height}) --`);
  const ok = (m) => console.log('  ok  ' + m);
  let bad = 0;
  const fail = (m) => { console.error('  FAIL ' + m); bad++; };
  const check = (c, p, f) => (c ? ok(p) : fail(f));
  const mobile = viewport.width <= 960;
  const surface = mobile ? '.mc-chat-mode' : '#waiting-on-you';

  const posts = [];
  let followupStatus = 200;
  let pendingNow = entries();
  let planFetches = 0;
  let planFailNext = false;
  let PLAN_ID = 'pidB1', filePlanId = 'pidB1', planText = PLAN_TEXT;
  let browser, code = 1;
  try {
    browser = await chromium.launch();
    const page = await (await browser.newContext({ viewport })).newPage();
    const errs = [];
    page.on('pageerror', (e) => errs.push(e.message || String(e)));
    await page.route('**/*', (route) => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      const json = (o, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(o) });
      if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
      if (STATIC[path]) return route.fulfill({ status: 200, contentType: STATIC[path][0], body: STATIC[path][1] });
      if (path === '/api/projects') return json(projects());
      if (path === '/api/config') return json({});
      if (path === '/api/floor/pending') return json(pendingNow);
      if (path === '/api/floor') {
        return json({ counts: { figures: 1, rooms: 1, quiet: 0 }, poll_seconds: 3600, bench: [], quiet: [], activity_states: true,
          rooms: [{ id: 'smoke_alpha', name: 'Alpha', emoji: '', color: '', figures: [{
            session_id: 'sidA', claude_session_id: 'csA', state: 'asking', reason: 'question', name: 'Vector',
            task: 'pick a db', age: '1m', provider: 'claude', model: '', character: null, avatar: '' }] }] });
      }
      if (/\/agent\/plan-file$/.test(path)) {
        planFetches++;
        if (planFailNext) { planFailNext = false; return json({ error: 'file not found' }, 404); }
        return json({ path: '/p/plan.md', filename: 'plan.md', content: planText, plan_id: filePlanId });
      }
      if (req.method() === 'POST' && /\/agent\/followup$/.test(path)) {
        posts.push({ path, body: req.postData() || '' });
        if (followupStatus === 'other409') return json({ ok: false, delivered: false, error: 'allowance exhausted' }, 409);
        if (followupStatus === 409) return json({ ok: false, stale: true, error: 'question is no longer pending' }, 409);
        if (followupStatus === 502) return json({ ok: false, delivered: false, error: 'boom' }, 502);
        return json({ ok: true });
      }
      return route.abort();
    });

    await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => typeof window.renderWaitingOnYou === 'function' && typeof window.aipMountAll === 'function', null, { timeout: 15000 });
    // Count anything that would open the chat: the rows' own click handler.
    await page.evaluate(() => {
      window.__opened = 0;
      window.openProjectAtSession = () => { window.__opened++; };
      window.openProjectModal = () => { window.__opened++; };
    });
    const cards = `${surface} .aip`;
    await page.waitForFunction((s) => document.querySelectorAll(s).length === 3, cards, { timeout: 10000 });
    ok('three cards rendered in Waiting-on-you (chip question, plan, multi-select form)');
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/aip_${viewport.width}_woy.png` });

    // ── Chat parity: same answer through the chat's own fallback path ─────
    const chatBody = await page.evaluate(async () => {
      let captured = null;
      const orig = window.fetch;
      window.fetch = (u, o) => { captured = o && o.body; return Promise.resolve(new Response('{}', { status: 200 })); };
      const host = document.createElement('div');
      host.id = 'aq-parity'; host.className = 'agent-question'; host.dataset.qid = 'qa';
      host.innerHTML = '<div class="agent-question-text">Which database?</div>'
        + '<div class="agent-question-chips"><button class="agent-question-chip" data-label="Postgres">Postgres</button></div>';
      document.body.appendChild(host);
      window.submitQuestionChip('smoke_alpha', 'sidA', 'aq-parity', 0, host.querySelector('button'));
      window.fetch = orig; host.remove();
      return captured;
    });
    check(JSON.parse(chatBody).message === GOLDEN,
      'chat fallback still posts the golden answer message',
      'chat message differs from golden: ' + chatBody);

    // ── chip answer ───────────────────────────────────────────────────────
    const alpha = page.locator(`${surface} .aip[data-aip-sid="sidA"]`);
    await alpha.locator('.agent-question-chip', { hasText: 'Postgres' }).click();
    await page.waitForFunction((s) => /Answered/.test((document.querySelector(s) || {}).textContent || ''),
      `${surface} .aip[data-aip-sid="sidA"] .aip-status`, { timeout: 5000 });
    const p1 = posts[posts.length - 1];
    const b1 = JSON.parse(p1.body);
    check(/\/api\/project\/smoke_alpha\/agent\/followup$/.test(p1.path), 'POSTs /agent/followup for the right project', 'wrong path ' + p1.path);
    check(b1.message === GOLDEN, 'overview message equals the golden literal', 'overview message: ' + b1.message);
    check(b1.message === JSON.parse(chatBody).message, 'overview message equals what the chat posted', 'message differs from chat');
    check(JSON.stringify(b1.expect) === JSON.stringify({ kind: 'question', question_id: 'qa' }) && b1.session_id === 'sidA',
      'body carries session_id and expect{question_id}', 'body: ' + p1.body);
    const keys = Object.keys(b1);
    check(mobile ? keys.join() === 'message,session_id,expect,client' : keys.join() === 'message,session_id,expect',
      mobile ? 'phone: client:"mobile" tagged, key order message,session_id,expect,client' : 'desktop: no client tag',
      'body keys: ' + keys.join());
    check(await page.evaluate(() => window.__opened) === 0, 'answering did not open the chat (row click not fired)', 'row click leaked: chat opened');
    check(await alpha.locator('button.agent-question-chip').first().isDisabled(), 'chips disabled after answering', 'chips still enabled');

    // ── multi-select + Other, re-render safety, form submit ───────────────
    const gamma = page.locator(`${surface} .aip[data-aip-sid="sidC"]`);
    check(await gamma.locator('.aip-form').isHidden(), 'form collapsed behind "Answer here"', 'form open by default');
    await gamma.locator('.aip-toggle').click();
    await gamma.locator('input[value="API"]').check();
    await gamma.locator('input[value="__other__"]').check();
    const other = gamma.locator('input.agent-question-other');
    await other.fill('docs, too');
    await other.focus();
    await page.evaluate(() => window.renderWaitingOnYou && window.renderWaitingOnYou());
    if (mobile) await page.evaluate(() => { const c = document.getElementById('projects-col'); renderMobileChatList(c); });
    const gamma2 = page.locator(`${surface} .aip[data-aip-sid="sidC"]`);
    check(await gamma2.locator('input.agent-question-other').inputValue() === 'docs, too'
      && await gamma2.locator('input[value="API"]').isChecked(),
      'a poll re-render keeps the typed Other text and ticked option', 'typed answer lost on re-render');
    check(await page.evaluate(() => document.activeElement && document.activeElement.classList.contains('agent-question-other')),
      'focus survives the re-render', 'focus lost on re-render');
    await gamma2.locator('button[data-aip-act="submit"]').click();
    await page.waitForFunction((s) => /Answered/.test((document.querySelector(s) || {}).textContent || ''),
      `${surface} .aip[data-aip-sid="sidC"] .aip-status`, { timeout: 5000 });
    const b2 = JSON.parse(posts[posts.length - 1].body);
    check(b2.message.endsWith('Q: Which areas?\nA: API, docs, too'), 'multi-select + Other joined with ", " like the chat', 'message: ' + b2.message);

    // ── plan: no Approve until the text is shown ──────────────────────────
    const beta = page.locator(`${surface} .aip[data-aip-sid="sidB"]`);
    check(await beta.locator('.btn-plan-approve').count() === 0 && planFetches === 0, 'no Approve and no plan fetched before Review', 'Approve present before the plan is shown');
    // A failed load is shown as a failure, offers no Approve, and is NOT cached.
    planFailNext = true;
    await beta.locator('.aip-toggle').click();
    await beta.locator('.aip-plan-body .aip-err').waitFor({ timeout: 5000 });
    check(await beta.locator('.btn-plan-approve').count() === 0 && planFetches === 1, 'failed plan load: error shown, no Approve', 'Approve offered after a failed load');
    await beta.locator('.aip-toggle').click();   // close
    await beta.locator('.aip-toggle').click();   // reopen -> must refetch
    await beta.locator('.btn-plan-approve').waitFor({ timeout: 5000 });
    check(planFetches === 2, 'reopening after a failed load refetches (failure was not cached)', 'plan fetches: ' + planFetches);
    check(await beta.locator('.plan-card-steps li').count() === 3, 'plan steps rendered before Approve is offered', 'plan steps not rendered');
    await beta.locator('.aip-toggle').click();
    await beta.locator('.aip-toggle').click();
    check(await beta.locator('.plan-card-steps li').count() === 3 && await beta.locator('.btn-plan-approve').isVisible(),
      'closing and reopening the plan shows it again', 'reopened plan is blank');

    // The agent revises the plan: the card is for a different plan now. The old
    // text must not carry over, so Approve is gone until the new text is shown.
    PLAN_ID = 'pidB2'; filePlanId = 'pidB2'; planText = PLAN_TEXT + '\n4. Extra step';
    pendingNow = entries(PLAN_ID);
    await page.evaluate(() => window.aipEnsurePending(true));
    await page.waitForFunction((s) => document.querySelector(s + ' .aip[data-aip-sid="sidB"]') && !document.querySelector(s + ' .aip[data-aip-sid="sidB"] .btn-plan-approve'), surface, { timeout: 5000 });
    ok('a revised plan re-keys the card: old plan text and Approve are gone');
    await beta.locator('.aip-toggle').click();
    await beta.locator('.btn-plan-approve').waitFor({ timeout: 5000 });
    check(planFetches === 3 && await beta.locator('.plan-card-steps li').count() === 4, 'revised plan is fetched and shown before Approve', 'revised plan not shown: fetches ' + planFetches);
    await beta.locator('.btn-plan-approve').click();
    await page.waitForFunction((s) => /Plan approved/.test((document.querySelector(s) || {}).textContent || ''),
      `${surface} .aip[data-aip-sid="sidB"] .aip-status`, { timeout: 5000 });
    const b3 = JSON.parse(posts[posts.length - 1].body);
    check(b3.message === 'Plan approved, please continue.' && JSON.stringify(b3.expect) === '{"kind":"plan","plan_id":"pidB2"}' && b3.session_id === 'sidB',
      'plan approval posts the chat\'s exact message + expect{plan}', 'plan body: ' + JSON.stringify(b3));
    check(await page.evaluate(() => window.__opened) === 0, 'plan controls did not open the chat', 'chat opened from plan controls');

    // ── stale (409): the agent was answered elsewhere since the last poll ──
    followupStatus = 409;
    pendingNow = [{ ...entries()[0], question_id: 'qa2', session_id: 'sidA2' }];
    await page.evaluate(() => window.aipEnsurePending(true));
    const staleCard = page.locator('.aip[data-aip-sid="sidA2"]').first();
    await staleCard.waitFor({ timeout: 5000 });
    const before = posts.length;
    await staleCard.locator('.agent-question-chip', { hasText: 'Postgres' }).click();
    await page.waitForFunction(() => /Already answered/.test(document.body.textContent), null, { timeout: 5000 });
    ok('409 stale shows "Already answered"');
    check(posts.length === before + 1 && JSON.parse(posts[posts.length - 1].body).expect.question_id === 'qa2',
      'the stale click sent expect for the card it showed', 'stale POST body wrong');
    check(await staleCard.locator('button.agent-question-chip').first().isDisabled(), 'stale card inputs disabled', 'stale card still answerable');

    // ── a 409 WITHOUT stale:true (allowance / delivery refusal) is a failed
    //    delivery, never "Already answered" ──────────────────────────────
    followupStatus = 'other409';
    pendingNow = [{ ...entries()[0], question_id: 'qa4', session_id: 'sidA4' }];
    await page.evaluate(() => window.aipEnsurePending(true));
    const otherCard = page.locator('.aip[data-aip-sid="sidA4"]').first();
    await otherCard.waitFor({ timeout: 5000 });
    await otherCard.locator('.agent-question-chip', { hasText: 'Postgres' }).click();
    await otherCard.locator('.aip-status.aip-err').waitFor({ timeout: 5000 });
    check(/Not delivered/.test(await otherCard.locator('.aip-status').innerText()) && !/Already answered/.test(await otherCard.locator('.aip-status').innerText()),
      'a non-stale 409 shows "Not delivered", not "Already answered"', 'non-stale 409 misreported');

    // ── 502 not delivered: inputs come back, error shown, never "Answered" ─
    followupStatus = 502;
    pendingNow = [{ ...entries()[0], question_id: 'qa3', session_id: 'sidA3' }];
    await page.evaluate(() => window.aipEnsurePending(true));
    const failCard = page.locator('.aip[data-aip-sid="sidA3"]').first();
    await failCard.waitFor({ timeout: 5000 });
    await failCard.locator('.agent-question-chip', { hasText: 'SQLite' }).click();
    await page.waitForFunction(() => /Not delivered/.test(document.body.textContent), null, { timeout: 5000 });
    check(!/Answered/.test(await failCard.locator('.aip-status').innerText()) && !(await failCard.locator('button.agent-question-chip').first().isDisabled()),
      '502 shows "Not delivered" and re-enables the card', '502 handled as success or card stuck disabled');

    const uncaught = errs.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
    uncaught.length ? uncaught.forEach((e) => fail('uncaught page error: ' + e)) : ok('no uncaught page errors');
    code = bad ? 1 : 0;
  } catch (err) {
    console.error('harness error:', err && err.stack ? err.stack : err);
    code = 1;
  } finally {
    if (browser) await browser.close().catch(() => {});
  }
  return code;
}

async function runFloor() {
  console.log('\n-- Floor (1440x900) --');
  let bad = 0;
  const ok = (m) => console.log('  ok  ' + m);
  const fail = (m) => { console.error('  FAIL ' + m); bad++; };
  const posts = [];
  let browser;
  try {
    browser = await chromium.launch();
    const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
    const errs = [];
    page.on('pageerror', (e) => errs.push(e.message || String(e)));
    await page.route('**/*', (route) => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      const json = (o) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(o) });
      if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
      if (STATIC[path]) return route.fulfill({ status: 200, contentType: STATIC[path][0], body: STATIC[path][1] });
      if (path === '/api/projects') return json(projects());
      if (path === '/api/config') return json({});
      if (path === '/api/floor/pending') return json(entries());
      if (path === '/api/floor') {
        return json({ counts: { figures: 1, rooms: 1, quiet: 0 }, poll_seconds: 3600, bench: [], quiet: [], activity_states: true,
          rooms: [{ id: 'smoke_alpha', name: 'Alpha', emoji: '', color: '', figures: [{
            session_id: 'sidA', claude_session_id: 'csA', state: 'asking', reason: 'question', name: 'Vector',
            task: 'pick a db', age: '1m', provider: 'claude', model: '', character: null, avatar: '' }] }] });
      }
      if (req.method() === 'POST' && /\/agent\/followup$/.test(path)) { posts.push(req.postData() || ''); return json({ ok: true }); }
      return route.abort();
    });
    await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => typeof window.openFloor === 'function', null, { timeout: 15000 });
    await page.evaluate(() => { window.__opened = 0; window.floorOpenFigure = () => { window.__opened++; }; openFloor(); });
    const card = page.locator('#floor-body .fl-fig .aip[data-aip-sid="sidA"]');
    await card.waitFor({ timeout: 8000 });
    ok('Floor figure renders the same card under an asking figure');
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/aip_floor.png` });
    await card.locator('.agent-question-chip', { hasText: 'Postgres' }).click();
    await page.waitForFunction(() => /Answered/.test((document.querySelector('#floor-body .aip .aip-status') || {}).textContent || ''), null, { timeout: 5000 });
    const b = JSON.parse(posts[0]);
    if (b.message === GOLDEN && b.expect.question_id === 'qa') ok('Floor answer posts the golden message with expect');
    else fail('Floor body: ' + posts[0]);
    if (await page.evaluate(() => window.__opened) === 0) ok('Floor click did not open the chat');
    else fail('Floor click leaked to the figure');
    const uncaught = errs.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
    uncaught.length ? uncaught.forEach((e) => fail('uncaught page error: ' + e)) : ok('no uncaught page errors');
  } catch (err) {
    console.error('harness error:', err && err.stack ? err.stack : err);
    bad++;
  } finally {
    if (browser) await browser.close().catch(() => {});
  }
  return bad;
}

let bad = 0;
bad += await runFloor();
bad += await runOnce({ width: 1440, height: 900 }, 'desktop');
bad += await runOnce({ width: 390, height: 844 }, 'phone 390px');
console.log(bad ? '\nFAILED' : '\nALL PASS');
process.exit(bad ? 1 : 0);
