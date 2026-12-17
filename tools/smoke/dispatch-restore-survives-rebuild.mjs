#!/usr/bin/env node
// FE14 follow-up (docs/_review/2026-11-16_04_frontend.md, FE14): dispatchAgent
// (new conversation) clears the task box and drops its textareaValues entry
// before the POST. When the dispatch fails (server says {ok:false}, or the
// request errors) it put the task back with a plain `input.value = task`, which
// writes no cache entry, and the modal rebuild that follows treats the cache as
// the source of truth: the prompt the user had typed was wiped. Same defect as
// sendFollowup's restore, at resume-preview.js on both failure paths.
import assert from 'node:assert/strict';
import { launch, scenario, runner, pid, sid } from './_send-harness.mjs';

const task = 'Investigate the flaky deploy.\nStart with the logs.';
const browser = await launch();
const t = runner('dispatch-restore-survives-rebuild');

async function failDispatch(options) {
  await scenario(browser, options, async ({ page, seen }) => {
    // The "new conversation" screen with its task box, as a user reaches it.
    await page.evaluate(pid => { agentConvNew[pid] = true; delete activeAgentTab[pid]; refreshModal(); }, pid);
    const box = page.locator(`#agent-task-${pid}`);
    await box.waitFor();
    await box.fill(task);                      // fires `input`, so the cache holds the text
    // The failure path ends in alert(); seeing it means the restore + rebuild ran.
    const alerted = page.waitForEvent('dialog').then(d => d.accept());
    await page.evaluate(pid => { dispatchAgent(pid); }, pid);
    await alerted;
    assert.equal(seen.dispatches, 1, 'the dispatch POST was made once');
    await page.evaluate(() => refreshModal());
    await page.waitForTimeout(300);
    await page.evaluate(() => refreshModal());
    await page.waitForTimeout(300);
    assert.equal(await page.locator(`#agent-task-${pid}`).inputValue(), task,
      'the task box kept the prompt after the failed dispatch and two rebuilds');
    assert.equal(await page.evaluate(pid => textareaValues[`agent-task-${pid}`], pid), task,
      'textareaValues (the rebuild source of truth) carries the restored prompt');
  });
}

async function retryFreshChat({ page }) {
  await page.setViewportSize({ width: 1400, height: 900 });
  const prior = { session_id: sid, claude_session_id: 'native-send-harness',
    provider: 'claude', trigger_type: 'manual', task: 'Earlier chat' };
  await page.route('**/agent/log?view=list', route => route.fulfill({ json: [prior] }));
  await page.evaluate(pid => window.loadAgentLog(pid), pid);
  await page.evaluate(pid => window.newAgentTab(pid), pid);
  const box = page.locator(`#agent-task-${pid}`);
  await box.fill(task);

  const send = async () => {
    const sent = page.waitForRequest(request => new URL(request.url()).pathname.endsWith('/agent/dispatch'));
    const alerted = page.waitForEvent('dialog').then(d => d.accept());
    await box.press('Enter');
    const body = (await sent).postDataJSON();
    await alerted;
    return body;
  };
  assert.equal((await send()).resume_conversation_id, undefined, 'New Chat starts with no resume');
  await page.evaluate(pid => window.loadAgentLog(pid), pid);
  const retry = await send();
  assert.equal(retry.task, task);
  assert.equal(retry.resume_conversation_id, undefined, 'retry must stay fresh with an eligible previous chat');
}

// The first-run auth gate: no POST at all, the prompt is put back and a toast
// tells the user to sign in (resume-preview.js, before the dispatch is built).
const authGate = () => scenario(browser, {}, async ({ page, seen }) => {
  await page.evaluate(pid => {
    window.providerAuthKnownBad = () => true;
    window.showToast = () => {};
    agentConvNew[pid] = true; delete activeAgentTab[pid]; refreshModal();
  }, pid);
  const box = page.locator(`#agent-task-${pid}`);
  await box.waitFor();
  await box.fill(task);
  await page.evaluate(pid => { dispatchAgent(pid); }, pid);
  await page.waitForTimeout(300);
  assert.equal(seen.dispatches || 0, 0, 'the auth gate stops the dispatch before any POST');
  await page.evaluate(() => refreshModal());
  await page.waitForTimeout(300);
  assert.equal(await page.locator(`#agent-task-${pid}`).inputValue(), task,
    'the task box kept the prompt after the auth gate and a rebuild');
  assert.equal(await page.evaluate(pid => textareaValues[`agent-task-${pid}`], pid), task,
    'textareaValues carries the restored prompt');
});

try {
  await t.step('dispatch refused ({ok:false}): the prompt survives the rebuild', async () => {
    await failDispatch({ dispatchReply: { ok: false, error: 'Could not start' } });
  });
  await t.step('dispatch request errors: the prompt survives the rebuild', async () => {
    await failDispatch({ dispatchNetworkError: true });
  });
  await t.step('refused desktop New Chat stays fresh on retry', () =>
    scenario(browser, { dispatchReply: { ok: false, error: 'Could not start' } }, retryFreshChat));
  await t.step('first-run auth gate: the prompt survives the rebuild', authGate);
} finally {
  t.done();
  await browser.close();
}
