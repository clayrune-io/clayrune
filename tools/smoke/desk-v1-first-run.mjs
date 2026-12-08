import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { eachViewport, root } from './_desk-c11.mjs';

const service = JSON.parse(execFileSync(process.env.MC_PYTHON || 'python', ['-c',
  'import json; from mc.desk_connect.type_view import project_service; print(json.dumps(project_service("x")))'],
{ cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONIOENCODING: 'utf-8' } }));
const passcode = 'fixture-passcode';
const today = '2026-12-07';
const account = {
  id: 'first-account', platform: 'x', identity: 'example', label: '@example',
  connected: true, capability: 'manual', publish: { ready: true },
};
let activity;

function seed({ projects, accounts, campaigns }) {
  accounts.length = campaigns.length = 0;
  projects[0].presence.desk_agent = 'global:dave';
}

function setUp({ accounts, campaigns }) {
  activity = { loads: 0, accountReads: 0, commits: 0, campaigns };
  return ({ method, path, req, json }) => {
    if (path === '/api/desk/workspace') activity.loads++;
    if (path === '/api/desk/accounts' && method === 'GET') {
      activity.accountReads++;
      return json(accounts);
    }
    if (path === '/api/characters') return json([{ scope: 'global', name: 'dave', agent_name: 'Dave' }]);
    if (path === '/api/desk/projects/p0/chat/read') return json({ agent: { ref: 'global:dave', name: 'Dave' }, thread: [] });
    if (path === '/api/secrets') return json({ secrets: [{ name: 'x.fixture', username: 'example', entry_type: 'login', scope: 'global' }] });
    if (path === '/api/secrets/vault-lock') return json({ state: 'unlocked', configured: true });
    if (path === '/api/browser/profiles') return json({ profiles: [] });
    if (path === '/api/browser/agent-read') return json({ policies: {}, profiles: [] });
    if (path === '/api/desk/engines') return json({ engines: [] });
    if (path === '/api/desk/connect/custom/connections') return json({ connections: [] });
    if (path === '/api/desk/connect/suggest') return json({ suggestions: [] });
    if (path === '/api/desk/connect/types') return json(service);
    if (path === '/api/desk/connect/signin/options') return json({ routes: [], logins: [], vault_locked: false });
    if (path.startsWith('/api/desk/connect/permissions/') && method === 'GET') return json({ policy: { state: 'none', scopes: [] } });
    if (path === '/api/desk/connect/permissions/commit') {
      assert.equal(req.postDataJSON().passcode, passcode);
      return json({ ok: true, policy: { state: 'explicit', scopes: [] } });
    }
    if (path === '/api/desk/connect/browser-setup/commit') {
      const body = req.postDataJSON();
      assert.equal(body.passcode, passcode);
      activity.commits++;
      accounts.push({ ...account });
      return json({ ok: true, account_id: account.id, account_created: true, service: 'x',
        route_id: 'x-browser', browser_profile: body.draft.browser_profile, profile_state: 'new' });
    }
    return null;
  };
}

await eachViewport(async ({ width, tone, page, home, editor, pieces, writes, close, save, openDesk }) => {
  await page.evaluate(() => {
    const body = document.getElementById('desk-v1-body');
    const selector = '[data-campaign-drawer], [data-campaign-sheet], #desk-v1-home-board, [data-studio-create]';
    window.firstRunVisitedSetup = !!body.querySelector(selector);
    const observe = new MutationObserver((records) => {
      for (const { addedNodes } of records) for (const node of addedNodes) {
        if (node.nodeType === Node.ELEMENT_NODE && (node.matches(selector) || node.querySelector(selector))) {
          window.firstRunVisitedSetup = true;
        }
      }
    });
    observe.observe(document.querySelector('#modal-layer'), { childList: true, subtree: true });
  });
  assert.equal(await page.evaluate(() => window.deskV1Depth()), 1);
  assert.equal(await page.locator('body').evaluate((body) => body.classList.contains('tone-warm')), tone === 'warm');
  const strip = home.locator('[data-home-first-run]');
  const button = strip.getByRole('button');
  const guide = page.locator('[data-bar-first-guidance]');
  const bar = page.locator('.desk-v1-agent-bar');
  async function card(line, label, guidance) {
    assert.equal(await strip.locator('p').count(), 1);
    assert.equal(await strip.locator('p').textContent(), line);
    assert.equal(await button.count(), 1);
    assert.equal(await button.textContent(), label);
    assert.equal(await guide.textContent(), guidance);
    assert.equal(await guide.isVisible(), true);
    assert.equal(await bar.locator('[data-bar-latest]').isVisible(), false);
    assert.equal(await bar.getByRole('button', { name: /^Ask/ }).count(), 0);
    const action = await button.boundingBox();
    const agentBar = await bar.boundingBox();
    assert.ok(action.y + action.height <= agentBar.y, 'the action is above the agent bar');
    assert.ok(action.y + action.height <= await page.evaluate(() => visualViewport.height));
    assert.ok(action.x >= 0 && action.x + action.width <= width);
  }
  const connect = () => card('Connect an account to write your first post.', '+ Connect',
    'Connect an account and you can write your first post here.');
  const newPost = () => card('Write your first post.', '+ New post',
    'Your account is connected. Choose New post to write your first post.');
  await connect();
  const opens = activity.loads;
  if (width === 390) {
    await page.locator('[data-bar-message]').focus();
    await page.setViewportSize({ width: 390, height: 460 });
    await connect();
    await page.locator('[data-bar-message]').blur();
    await page.setViewportSize({ width: 390, height: 844 });
    await button.click();
    await page.locator('[data-conn-detail="add"]').waitFor();
    await page.evaluate(() => history.back());
    await strip.waitFor();
    await connect();
  }

  await button.click();
  await page.locator('[data-conn-detail="add"]').waitFor();
  const wizard = page.locator('[data-cfw-primary]');
  const step = (name) => page.locator(`[data-cfw-step="${name}"]`).waitFor();
  await page.locator('[data-cfw-input]').fill('x.com');
  await page.locator('[data-cfw-input]').press('Enter');
  await step('connection');
  await page.locator('[data-cfw-type][value="x-browser"]').check();
  await wizard.click();
  await step('setup');
  const savedLogin = page.locator('[data-lg-mode][value="saved"]');
  if (await savedLogin.isVisible()) await savedLogin.check();
  await page.locator('[data-lg-pick]').selectOption('x.fixture');
  await wizard.click();
  await step('permissions');
  await wizard.click();
  await step('review');
  await wizard.click();
  await page.locator('input[id^="hp-passcode-"]').fill(passcode);
  await page.locator('.modal-content .btn-add:visible').click();
  await step('result');
  await page.locator(`[data-conn-tile="${account.id}"]`).waitFor({ state: 'attached' });
  assert.equal(activity.commits, 1, 'the save result is shown before leaving Connections');
  const reads = activity.accountReads;
  await wizard.click();
  await strip.waitFor();
  await newPost();
  assert.equal(activity.loads, opens, 'return does not reload the workspace');
  assert.ok(activity.accountReads > reads, 'Done refreshed accounts');
  assert.equal(await page.evaluate(() => window.deskV1Depth()), 1);
  if (width === 390) await home.locator('[data-home-filters]').click();
  const tick = home.locator(`[data-home-account="${account.id}"]`);
  assert.match(await tick.locator('..').innerText(), /@example/);
  assert.ok(await tick.isVisible());
  assert.ok(await tick.isChecked());
  if (width === 390) await home.locator('[data-home-filters]').click();
  await newPost();

  await button.click();
  await editor.waitFor();
  assert.equal(await guide.isVisible(), false, 'the agent bar follows the composer while it is open');
  assert.equal(await editor.locator('[data-composer-day]').inputValue(), today);
  assert.equal(await editor.locator('[data-composer-campaign]').textContent(), 'No campaign');
  await editor.locator(`[data-composer-channel="${account.id}"]`).click();
  assert.equal(await editor.locator('[data-composer-guidance]').textContent(), '');
  await editor.locator('[data-composer-text]').fill('My first Desk post.');
  await save();
  assert.equal(pieces[0].campaignId, null);
  assert.equal(pieces[0].versions[0].channelId, account.id);
  await close();
  assert.equal(await strip.count(), 0);
  assert.equal(await guide.isVisible(), false);
  assert.equal(await home.locator(`[data-home-day="${today}"] [data-home-post="${pieces[0].id}"]`).count(), 1);
  assert.equal(await page.evaluate(() => window.firstRunVisitedSetup), false);
  assert.equal(writes.some(({ path }) => path.includes('/campaigns')), false);
  console.log(`PASS ${width} ${tone}: empty calendar, Connect and return, checked account, dated standalone draft, one action per step${width === 390 ? ', phone Back and reduced viewport' : ''}`);
  if (width === 1440 && tone === 'warm') {
    pieces.length = 0;
    activity.campaigns.push({ id: 'slot-label', projectId: 'p0', state: 'draft', plan: { title: 'Slots' },
      when: { slots: [{ id: 'next-month', at: '2027-01-02T20:00:00Z', origin: 'user' }] } });
    await openDesk();
    assert.equal(await strip.count(), 0);
    assert.equal(await guide.isVisible(), false);
    console.log('PASS a held time outside the visible range suppresses both first-post prompts');
  }
}, { oneProject: true, seed, setUp, themes: ['warm', 'dark'] });
