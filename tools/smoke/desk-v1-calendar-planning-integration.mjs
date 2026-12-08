import assert from 'node:assert/strict';
import { resolve } from 'node:path';
import { day, eachViewport } from './_desk-c11.mjs';

const agent = { ref: 'global:dave', name: 'Dave' };
const label = 'Launch notes';
const color = '#138787';
const title = 'A suggested launch note';
const at = day + 'T19:00:00Z';

function setUp({ projects, campaigns, pieces }) {
  projects[0].presence.desk_agent = agent.ref;
  projects[0].roster = [agent.ref];
  return ({ path, method, req, json }) => {
    if (path === '/api/characters') return json([{ scope: 'global', name: 'dave', agent_name: 'Dave' }]);
    if (path.endsWith('/chat/read')) return json({ agent, thread: [] });
    if (method === 'POST' && path === '/api/desk/campaigns') {
      const campaign = req.postDataJSON();
      assert.equal(campaign.color, 'teal');
      campaigns.push(campaign);
      return json(campaign, 201);
    }
    if (method === 'PATCH' && path.startsWith('/api/desk/campaigns/')) {
      const campaign = campaigns.find((row) => path.endsWith('/' + row.id));
      Object.assign(campaign, req.postDataJSON());
      return json(campaign);
    }
    if (method === 'POST' && path.endsWith('/chat')) {
      const { place, message } = req.postDataJSON();
      const campaign = campaigns.find((row) => row.id === place.campaign_id);
      assert.equal(campaign.plan.title, label);
      assert.equal(place.surface, 'calendar');
      assert.match(message, /^Suggest posts, times, accounts for this campaign/);
      const proposal = { id: 'suggest-launch', projectId: 'p0', campaignId: campaign.id,
        kind: 'post', title, body: '', versions: [], assets: [], suggestion: { title, at } };
      return json({ agent, turns: [
        { id: 'request', role: 'user', text: message, place },
        { id: 'response', role: 'agent', text: 'Try a launch note.', place },
      ], campaign: { when: campaign.when, suggestionCards: [proposal] } });
    }
    if (method === 'POST' && path.endsWith('/materialize')) {
      const proposal = req.postDataJSON();
      const campaign = campaigns.find((row) => path.endsWith('/' + row.id + '/materialize'));
      assert.equal(proposal.suggestion_id, 'suggest-launch');
      const draft = { id: 'launch-draft', projectId: 'p0', campaignId: campaign.id, kind: 'post',
        title, body: '', versions: [], assets: [], plannedAt: at };
      pieces.push(draft);
      return json(draft);
    }
    if (path === '/api/desk/pieces' && method === 'GET') return json(pieces);
  };
}

await eachViewport(async ({ width, tone, page, home, editor, close }) => {
  const mobile = width === 390;
  const rail = async () => {
    if (mobile && !await home.locator('[data-home-new-campaign]').isVisible()) {
      await home.locator('[data-home-filters]').click();
    }
  };
  const showDay = async () => {
    if (mobile) await home.locator('[data-home-day-pick="' + day + '"]').click();
  };
  const sheet = (key) => page.locator('dialog[data-calendar-sheet="' + key + '"]');
  const campaign = page.locator('dialog[data-campaign-sheet]');
  const openLabel = () => home.locator('[data-home-new-campaign]').click();
  const ask = () => home.locator('[data-home-ask-suggestions]').click();
  const add = () => home.locator('[data-home-new-post="' + day + '"]').click();
  const colourOf = (card) => card.evaluate((node) => node.style.getPropertyValue('--dc-campaign'));
  const closeByBack = async (popup, parent = home) => {
    await popup.waitFor();
    const historyEntry = await page.evaluate(() => [history.length, history.state?.mc]);
    await page.evaluate(() => history.back());
    await popup.waitFor({ state: 'detached' });
    await parent.waitFor();
    await page.waitForFunction(([length, mc]) => history.length === length && history.state?.mc === mc, historyEntry);
  };
  const capture = async (stage) => {
    const directory = process.env.DESK_MERGE_SMOKE_CAPTURES;
    if (directory) await page.screenshot({ path: resolve(directory, stage + '-' + width + '-' + tone + '.png'), animations: 'disabled' });
  };

  await rail();
  if (mobile) {
    await openLabel();
    await closeByBack(campaign);
    await ask();
    await closeByBack(sheet('ask-suggestions'));
    await showDay();
    await add();
    await closeByBack(sheet('new-post'));
    await add();
    await sheet('new-post').locator('[data-hold-time]').click();
    await closeByBack(sheet('hold-time'));
  }
  await rail();
  await openLabel();
  await campaign.locator('[data-cs-name]').fill(label);
  await campaign.locator('[data-palette="teal"]').click();
  await capture('campaign-label');
  await campaign.getByRole('button', { name: 'Create campaign' }).click();
  await campaign.waitFor({ state: 'detached' });
  const tick = home.getByRole('checkbox', { name: label });
  assert(await tick.isChecked());
  const id = await tick.getAttribute('data-home-campaign');

  await home.locator('[data-home-new-post=""]').click();
  const menu = sheet('new-post');
  assert.deepEqual(await menu.locator('[data-new-kind]').evaluateAll((buttons) => buttons.map((button) => button.dataset.newKind)),
    ['post', 'article', 'video', 'image']);
  await capture('post-kinds');
  await menu.locator('[data-new-kind="post"]').click();
  if (mobile) {
    await editor.locator('[data-composer-reuse]').click();
    await closeByBack(sheet('existing-post'), editor);
  }
  const missing = editor.locator('[data-composer-missing]');
  const guidance = page.locator('[data-bar-post-guidance]');
  const textLink = missing.getByRole('link', { name: 'text', exact: true });
  await textLink.click();
  assert.equal(await page.locator(':focus').getAttribute('data-composer-text'), '');
  assert.equal(await guidance.innerText(), 'This post has no text yet.');
  await editor.locator('[data-composer-channel="a0"]').click();
  const render = editor.locator('[data-render-kind="image"]');
  const openRender = async () => {
    await render.click();
    await editor.locator('[data-composer-render-brief] textarea').waitFor();
    const input = page.locator('.desk-v1-agent-window [data-chat-input]');
    await input.waitFor();
    assert.match(await input.inputValue(), /picture/);
    await input.fill('');
    await page.getByRole('button', { name: 'Close Desk chat' }).click();
  };
  await openRender();
  await capture('post-composer');
  await close();
  await showDay();
  await add();
  await menu.locator('[name="campaign"]').selectOption(id);
  await menu.locator('[data-hold-time]').click();
  const hold = sheet('hold-time');
  assert.equal(await hold.locator('[name="campaign"]').inputValue(), id);
  await capture('hold-time');
  await hold.getByRole('button', { name: 'Hold time' }).click();
  const held = home.locator('[data-slot-campaign="' + id + '"]');
  await held.waitFor();
  assert.equal(await colourOf(held), color);
  assert.equal(await held.locator('[data-post-missing-card]').count(), 0);
  await held.locator('[data-slot-open]').click();
  assert.equal(await editor.locator('[data-composer-day]').inputValue(), day);
  await textLink.click();
  assert.equal(await page.locator(':focus').getAttribute('data-composer-text'), '');
  assert.equal(await guidance.innerText(), 'This post has no text yet.');
  await editor.locator('[data-composer-channel="a0"]').click();
  await openRender();
  await capture('held-time-composer');
  await close();
  assert.equal(await guidance.isVisible(), false);

  await rail();
  await ask();
  const request = sheet('ask-suggestions');
  await request.locator('[name="campaign"]').selectOption(id);
  assert.equal(await request.locator('[name="project"]').isVisible(), false);
  await capture('ask-suggestions');
  await request.locator('form').getByRole('button', { name: 'Ask Dave' }).click();
  const suggestion = home.locator('[data-home-suggestion="suggest-launch"]');
  await suggestion.waitFor();
  assert.equal(await suggestion.locator('[data-post-missing-card]').count(), 0);
  assert.equal(await colourOf(suggestion), color);
  assert.equal(await colourOf(held), color);
  await page.getByText('Now on: Calendar · ' + label, { exact: true }).waitFor();
  await page.locator('[data-suggestion-connect]').waitFor();
  assert.equal(await guidance.isVisible(), false);
  await page.getByRole('button', { name: 'Close Desk chat' }).click();
  await capture('suggestion-and-hold');
  await suggestion.getByRole('button', { name: 'Accept' }).click();
  const accepted = home.locator('[data-home-post="launch-draft"]');
  await accepted.waitFor();
  assert.equal(await accepted.locator('[data-post-missing-card]').innerText(), 'Missing: text, account');
  assert.equal(await suggestion.count(), 0);
  await capture('accepted-draft-card');
  await accepted.locator('[data-home-open-piece]').click();
  await editor.waitFor();
  const closeButton = await editor.locator('[data-composer-close]').evaluate((button) => {
    const { x, y, width, height } = button.getBoundingClientRect();
    return { reachable: button.contains(document.elementFromPoint(x + width / 2, y + height / 2)),
      y, bodyScroll: button.closest('#desk-v1-body').scrollTop };
  });
  assert(closeButton.reachable, JSON.stringify(closeButton));
  assert.equal(await editor.locator('[data-composer-day]').inputValue(), day);
  assert.equal(await editor.locator('[data-composer-hour]').inputValue(), '11:00');
  assert.equal(await guidance.innerText(), 'This post has no text yet.');
  await capture('accepted-suggestion');
  console.log('PASS Desk 11c integration ' + width + ' ' + tone);
}, { oneProject: true, themes: ['warm', 'dark'], setUp });
