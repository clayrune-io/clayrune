import assert from 'node:assert/strict';
import { launch, scenario, runner, pid, sid, message, send } from './_send-harness.mjs';

const task = 'Keep this prompt when changing models.';
const offer = {
  allowance_blocked: true,
  error: 'Fable is out of allowance',
  tier_fallback: {
    provider: 'claude', model: 'opus',
    prompt: 'Fable limit reached (resets tomorrow at 3 PM). Continue on opus?',
  },
};
const browser = await launch();
const tests = runner('tier-fallback');

async function start(page) {
  await page.evaluate(pid => { agentConvNew[pid] = true; delete activeAgentTab[pid]; refreshModal(); }, pid);
  await page.locator(`#agent-task-${pid}`).fill(task);
  await page.evaluate(pid => dispatchAgent(pid), pid);
  const card = page.locator('.tier-fallback-card');
  await card.waitFor();
  assert.equal(await card.getByRole('status').textContent(), offer.tier_fallback.prompt);
  return card;
}

try {
  await tests.step('wait restores the draft and sends no retry', () =>
    scenario(browser, { dispatchReply: offer }, async ({ page, seen }) => {
      const card = await start(page);
      await page.evaluate(pid => window._repaintAgentOutput(activeAgentTab[pid]), pid);
      await card.getByRole('button', { name: 'Wait for reset' }).click();
      assert.equal(seen.dispatches, 1);
      assert.equal(await page.locator(`#agent-task-${pid}`).inputValue(), task);
    }));

  await tests.step('continue retries the original prompt with a one-time model choice', async () => {
    const requests = [];
    await scenario(browser, {
      dispatchReply: body => {
        requests.push(body);
        return requests.length === 1 ? offer : { ok: true, session_id: 'lower-model-session' };
      },
    }, async ({ page }) => {
      const card = await start(page);
      await card.getByRole('button', { name: 'Continue on opus this time' }).click();
      await page.waitForSelector('#agent-output-lower-model-session');
      assert.deepEqual(requests, [
        { task, source: 'ui', typed: { pasted: [] } },
        { task, source: 'ui', typed: { pasted: [] }, provider: 'claude', model: 'opus', tier_fallback_once: true },
      ]);
    });
  });

  await tests.step('follow-up offers a switch and retries in the same chat', () =>
    scenario(browser, { reply: { ...offer, status: 409 } }, async ({ page, output, seen }) => {
      await send(page);
      const card = output.locator('.tier-fallback-card');
      await card.waitFor();
      assert.equal(seen.posts, 1);
      await page.route('**/agent/send', route =>
        route.fulfill({ json: { ok: true, session_id: sid, route: 'followup' } }));
      const retry = page.waitForRequest(request => request.url().endsWith('/agent/send'));
      await card.getByRole('button', { name: 'Continue on opus this time' }).click();
      assert.deepEqual((await retry).postDataJSON(), {
        message, session_id: sid, provider: 'claude', model: 'opus', tier_fallback_once: true,
      });
    }));

  await tests.step('always retries only after the passcode-protected setting is saved', async () => {
    const requests = [], writes = [];
    await scenario(browser, {
      dispatchReply: body => {
        requests.push(body);
        return requests.length === 1 ? offer : {
          ok: true, session_id: 'automatic-session',
          tier_fallback_line: '[Tier fallback: fable → opus (Fable limit, resets tomorrow)]',
        };
      },
    }, async ({ page }) => {
      await page.route('**/api/local-auth/status', route => route.fulfill({ json: { configured: true } }));
      await page.route('**/api/config', route => {
        if (route.request().method() !== 'PUT') return route.fallback();
        writes.push(route.request().postDataJSON());
        return route.fulfill({ json: { ok: true } });
      });
      const card = await start(page);
      await card.getByRole('button', { name: 'Always fall back' }).click();
      const modal = page.locator('[data-modal-id^="__human-proof-"]');
      await modal.waitFor();
      assert.equal(requests.length, 1);
      await modal.evaluate(win => {
        const id = win.dataset.modalId;
        document.getElementById(`hp-passcode-${id}`).value = 'smoke-passcode';
        window._hpSubmit(id);
      });
      await page.waitForSelector('#agent-output-automatic-session');
      assert.equal(requests.length, 2);
      assert.deepEqual(requests[1], requests[0]);
      assert.equal(writes[0].tier_fallback_mode, 'auto');
      assert.match(await page.locator('#agent-output-automatic-session').innerText(), /Tier fallback: fable → opus/);
    });
  });

  await tests.step('settings row defaults to Ask and hydrates the saved mode', () =>
    scenario(browser, {}, async ({ page }) => {
      await page.evaluate(() => window.openSettingsToEngineFallback());
      const select = page.getByLabel('Model tier fallback');
      await select.waitFor();
      assert.equal(await select.inputValue(), 'ask');
      assert.equal(await select.evaluate(el => el.closest('.settings-section').id), 'engine-fallback-section');
      assert.deepEqual(await select.locator('option').evaluateAll(options => options.map(o => o.value)),
        ['ask', 'auto', 'off']);
      await page.route('**/api/config', route => route.fulfill({ json: { tier_fallback_mode: 'off' } }));
      await page.evaluate(() => window._renderSettings());
      assert.equal(await select.inputValue(), 'off');
    }));
} finally {
  tests.done();
  await browser.close();
}
