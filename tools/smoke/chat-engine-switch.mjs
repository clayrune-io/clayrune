#!/usr/bin/env node
// Moving a chat to another vendor: the model menu's vendor groups, a pick, and
// the "Continue on <Vendor>" limit card. Desktop and a 390 px phone. Hermetic:
// the real SPA served from memory, no live agent. Every scenario has its own
// browser context, so they all run at the same time.
// SHOTS=<dir> also writes a picture of the menu and the card at both widths.
import assert from 'node:assert/strict';
import { launch, scenario, runner, pid, sid, message, send } from './_send-harness.mjs';

const PROMPT = 'Claude is out of allowance (resets tomorrow at 3 PM). Continue on Codex?';
const LINE = '[Now on Codex. The conversation so far was carried over.]';
const refusal = {
  status: 409, ok: false, allowance_exhausted: true, vendor: 'claude', error: 'Claude is out of allowance',
  engine_offer: { provider: 'codex', model: '', label: 'Codex', from_label: 'Claude', prompt: PROMPT },
};
const switched = {
  ok: true, session_id: sid, route: 'engine-switch', provider: 'codex', model: 'gpt-6', pinned_model: '',
  engine_switched: { from: 'claude', to: 'codex', line: LINE },
};
const group = (provider, label, models, extra) => ({ provider, label, current: false, blocked: '', models, ...extra });
const claude = group('claude', 'Claude', [{ id: 'opus', label: 'Opus' }, { id: 'sonnet', label: 'Sonnet' }]);
const codex = group('codex', 'Codex', [{ id: 'gpt-6', label: 'GPT-6' }]);
const gemini = group('gemini', 'Gemini', [{ id: 'gemini-3-pro', label: 'Gemini 3 Pro' }],
  { blocked: 'Gemini is out of allowance too (resets at 6 PM).' });
const SIZES = [['desktop', { width: 1280, height: 900 }], ['phone', { width: 390, height: 844 }]];

const browser = await launch();
const tests = runner('chat-engine-switch');
const jobs = [];
const step = (name, fn) => jobs.push(tests.step(name, fn));
const shot = (page, name) => process.env.SHOTS
  ? page.screenshot({ path: `${process.env.SHOTS}/${name}.png` }) : null;

/** Answer the menu's GET with `groups` and its POST with `answer`; returns the POST bodies. */
async function engineRoute(page, groups, answer = { ok: true, pending: true }) {
  const picks = [];
  await page.route('**/agent/*/engine', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: { groups, fixed: '' } });
    picks.push(route.request().postDataJSON());
    return route.fulfill({ status: answer.status || 200, json: answer });
  });
  return picks;
}

const pill = page => page.locator('.model-switch').first();
async function openMenu(page) {
  // A phone folds the chat header to one line; a tap on it opens the full one.
  const line = page.locator('.mch-expand');
  if (await line.isVisible()) await line.click();
  await pill(page).click();
  const menu = page.locator('#chat-model-menu-pop');
  await menu.waitFor();
  return menu;
}
async function insideViewport(page, box, what) {
  const { width, height } = page.viewportSize();
  assert.ok(box.x >= 0 && box.x + box.width <= width + 0.5, `${what} fits across ${width}px: ${JSON.stringify(box)}`);
  assert.ok(box.y >= 0 && box.y + box.height <= height + 0.5, `${what} fits down ${height}px: ${JSON.stringify(box)}`);
}

try {
  for (const [size, viewport] of SIZES) {
    step(`${size}: the menu groups vendors, own one first, and a pick waits for the next message`, () =>
      scenario(browser, { viewport }, async ({ page, errors }) => {
        const picks = await engineRoute(page, [{ ...claude, current: true }, codex, gemini]);
        const menu = await openMenu(page);
        await menu.locator('[data-provider="codex"]').waitFor();
        assert.deepEqual(await menu.locator('.cms-group').evaluateAll(all => all.map(g => g.dataset.provider)),
          ['claude', 'codex', 'gemini']);
        assert.match(await menu.locator('[data-provider="claude"] .cms-vendor').textContent(), /This chat is here/);
        assert.match(await menu.locator('[data-provider="gemini"]').textContent(), /out of allowance too/);
        assert.equal(await menu.locator('[data-provider="gemini"] button:not([disabled])').count(), 0);
        await insideViewport(page, await menu.boundingBox(), 'the menu');
        await shot(page, `menu-${size}`);
        await menu.getByRole('button', { name: 'GPT-6' }).click();
        await page.waitForFunction(() => smokeToasts.length);
        assert.deepEqual(picks, [{ provider: 'codex', model: 'gpt-6' }]);
        assert.match(await pill(page).textContent(), /Codex.*from your next message/);
        assert.deepEqual(await page.evaluate(() => smokeToasts), ['Codex answers from your next message']);
        assert.deepEqual(errors(), []);
      }));

    step(`${size}: the limit card moves the chat and resends the message with one click`, () =>
      scenario(browser, { viewport, reply: refusal }, async ({ page, output, input, seen, errors }) => {
        await send(page);
        const card = output.locator('.tier-fallback-card');
        await card.waitFor();
        assert.equal(await card.getByRole('status').textContent(), PROMPT);
        assert.deepEqual(await card.getByRole('button').allTextContents(), ['Continue on Codex', 'Wait for reset']);
        await card.scrollIntoViewIfNeeded();
        await insideViewport(page, await card.boundingBox(), 'the card');
        await shot(page, `card-${size}`);
        const resent = [];
        let moved = false;
        await page.route('**/agent/status', route => moved
          ? route.fulfill({ json: { sessions: [{ session_id: sid, status: 'running', provider: 'codex',
            agent_model: 'gpt-6', log_lines: [] }] } }) : route.fallback());
        await page.route('**/agent/send', route => {
          resent.push(route.request().postDataJSON());
          moved = true;
          return route.fulfill({ json: switched });
        });
        await card.getByRole('button', { name: 'Continue on Codex' }).dblclick();
        await page.waitForFunction(() => /Codex/.test(document.querySelector('.model-switch')?.textContent || ''));
        if (size === 'phone') await page.waitForFunction(() => document.querySelector('.mch-model')?.textContent === 'gpt-6');
        assert.equal(seen.posts, 1);
        assert.equal(resent.length, 1, 'a double click sends once');
        const { switch_engine: move, client, ...rest } = resent[0];
        assert.equal(client, size === 'phone' ? 'mobile' : undefined);
        assert.deepEqual(rest, { message, session_id: sid });
        assert.ok(move.request_id, 'the click carries an id');
        assert.deepEqual({ provider: move.provider, model: move.model }, { provider: 'codex', model: '' });
        assert.equal(await output.locator('.tier-fallback-card').count(), 0);
        assert.equal(await input.inputValue(), '');
        assert.deepEqual(errors(), []);
      }));
  }

  step('phone: the one-line header names the vendor when its model is the default', () =>
    scenario(browser, { viewport: SIZES[1][1] }, async ({ page }) => {
      await page.evaluate(({ pid, sid }) => {
        agentStatusCache[sid].provider = 'codex';
        refreshModalById(pid);
      }, { pid, sid });
      await page.waitForFunction(() => document.querySelector('.mch-model')?.textContent === 'Codex');
    }));

  step('a chat on Codex lists Codex first and can go back to Claude', () =>
    scenario(browser, {}, async ({ page }) => {
      const picks = await engineRoute(page, [{ ...codex, current: true }, claude]);
      await page.evaluate(({ pid, sid }) => {
        Object.assign(agentStatusCache[sid], { provider: 'codex', agentModel: 'gpt-6' });
        refreshModalById(pid);
      }, { pid, sid });
      assert.match(await pill(page).textContent(), /Codex/);
      const menu = await openMenu(page);
      await menu.locator('[data-provider="claude"]').waitFor();
      assert.deepEqual(await menu.locator('.cms-group').evaluateAll(all => all.map(g => g.dataset.provider)),
        ['codex', 'claude']);
      await menu.locator('[data-provider="claude"]').getByRole('button', { name: 'Opus' }).click();
      await page.waitForFunction(() => smokeToasts.length);
      assert.deepEqual(picks, [{ provider: 'claude', model: 'opus' }]);
    }));

  step('a refused pick puts the old choice back and says why', () =>
    scenario(browser, {}, async ({ page }) => {
      await engineRoute(page, [{ ...claude, current: true }, codex],
        { status: 409, error: 'Codex is not signed in on this computer.' });
      const before = await pill(page).textContent();
      const menu = await openMenu(page);
      await menu.getByRole('button', { name: 'GPT-6' }).click();
      await page.waitForFunction(() => smokeToasts.length);
      assert.match((await page.evaluate(() => smokeToasts))[0], /Codex is not signed in/);
      assert.equal(await pill(page).textContent(), before);
    }));

  step('a switch refused at send time keeps the typed message', () =>
    scenario(browser, { reply: { status: 409, ok: false, delivered: false, engine_switch_refused: true,
      error: 'Codex did not start: no such model' } }, async ({ page, input }) => {
      await page.evaluate(sid => { agentStatusCache[sid].engineChoice = { provider: 'codex', model: '' }; }, sid);
      await send(page);
      await page.waitForFunction(({ sid, message }) =>
        document.getElementById(`agent-followup-${sid}`)?.value === message, { sid, message });
      assert.equal(await input.inputValue(), message);
      assert.equal(await page.evaluate(sid => agentStatusCache[sid].engineChoice, sid), null);
    }));

  step('"Wait for reset" puts the message back in the box and sends nothing', () =>
    scenario(browser, { reply: refusal }, async ({ page, output, input, seen }) => {
      await send(page);
      const card = output.locator('.tier-fallback-card');
      await card.waitFor();
      await card.getByRole('button', { name: 'Wait for reset' }).click();
      await page.waitForFunction(({ sid, message }) =>
        document.getElementById(`agent-followup-${sid}`)?.value === message, { sid, message });
      assert.equal(await input.inputValue(), message);
      assert.equal(seen.posts, 1);
    }));

  step('a free lower tier of the same vendor keeps its own card', () =>
    scenario(browser, { reply: { ...refusal, tier_fallback: { provider: 'claude', model: 'opus',
      prompt: 'Fable limit reached. Continue on opus?' } } }, async ({ page, output }) => {
      await send(page);
      const card = output.locator('.tier-fallback-card');
      await card.waitFor();
      assert.deepEqual(await card.getByRole('button').allTextContents(),
        ['Continue on opus this time', 'Always fall back', 'Wait for reset']);
    }));

  step('a new chat refused for allowance starts on the other vendor', async () => {
    const requests = [];
    const task = 'Start this somewhere that can run.';
    await scenario(browser, { dispatchReply: body => {
      requests.push(body);
      return requests.length === 1 ? { ...refusal, status: undefined } : { ok: true, session_id: 'moved-session' };
    } }, async ({ page }) => {
      await page.evaluate(pid => { agentConvNew[pid] = true; delete activeAgentTab[pid]; refreshModal(); }, pid);
      await page.locator(`#agent-task-${pid}`).fill(task);
      await page.evaluate(pid => dispatchAgent(pid), pid);
      await page.locator('.tier-fallback-card').getByRole('button', { name: 'Continue on Codex' }).click();
      await page.waitForSelector('#agent-output-moved-session');
      assert.equal(requests.length, 2);
      assert.equal(requests[1].task, task);
      assert.equal(requests[1].provider, 'codex');
      assert.equal(requests[1].cross_provider_handoff, undefined);
    });
  });

  await Promise.all(jobs);
} finally {
  await browser.close();
  tests.done();
}
