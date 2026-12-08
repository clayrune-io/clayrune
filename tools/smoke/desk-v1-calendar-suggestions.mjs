import assert from 'node:assert/strict';
import { day, eachViewport } from './_desk-c11.mjs';

const at = '2026-12-09T19:00:00Z';
const ids = ['suggest-dated', 'suggest-undated'];

function seed({ projects, pieces, campaigns }) {
  projects[0].presence.desk_agent = 'global:dave';
  projects[0].roster = ['global:dave'];
  campaigns[0].when = { slots: [{ id: 'proposed-time', at, origin: 'agent', state: 'suggested' }] };
  pieces.push(
    { id: 'source', campaignId: 'c0', projectId: 'p0', title: 'Source post', kind: 'post',
      body: 'Copy this text', versions: [], assets: [] },
    ...ids.map((id, i) => ({
      id, campaignId: 'c0', projectId: 'p0', title: i ? 'Undated idea' : 'Dated idea',
      kind: 'post', versions: [], assets: [],
      suggestion: i ? { title: 'Undated idea' } : { title: 'Dated idea', channelId: 'a1', at },
    })),
  );
}

function apiFixture({ method, path, req, fixture, writes }) {
  const { campaigns, pieces } = fixture;
  const agent = { ref: 'global:dave', name: 'Dave' };
  if (path === '/api/desk/projects/p0/chat/read') return { body: { agent, thread: [] } };
  if (path === '/api/desk/projects/p0/chat') {
    const body = req.postDataJSON();
    writes.push({ method, path, body });
    return { body: { agent, turns: [
      { id: `question-${writes.length}`, role: 'user', text: body.message, place: body.place },
      { id: `answer-${writes.length}`, role: 'agent', text: 'Use a blog for longer posts.', place: body.place },
    ] } };
  }
  if (method === 'GET' && path === '/api/desk/pieces') return { body: pieces.filter((row) => !row.suggestion) };
  if (method === 'GET' && path.endsWith('/storyboard')) return { body: { rev: 0, story: '', scenes: [], pending_edits: [] } };
  if (method === 'POST' && path.endsWith('/materialize')) {
    const body = req.postDataJSON();
    writes.push({ method, path, body });
    const piece = pieces.find((row) => row.id === body.suggestion_id);
    delete piece.suggestion;
    piece.id = 'accepted-draft';
    piece.versions = [{ id: 'accepted-version', channelId: 'a1', state: 'drafting', publishAt: at }];
    return { body: piece };
  }
  if (method === 'POST' && path.endsWith('/dismiss')) {
    writes.push({ method, path });
    pieces.splice(pieces.findIndex((row) => path.endsWith(`/${row.id}/dismiss`)), 1);
    return { body: { ok: true } };
  }
  if (method === 'PATCH' && path === '/api/desk/campaigns/c0') {
    const body = req.postDataJSON();
    writes.push({ method, path, body });
    campaigns[0].when = body.when;
    return { body: campaigns[0] };
  }
}

await eachViewport(async ({ width, tone, page, home, editor, dayNew, close, openDesk, writes }) => {
  const dayCell = () => home.locator(`[data-home-day="${day}"]`);
  const showDay = async () => {
    if (width === 390) await home.locator(`[data-home-day-pick="${day}"]`).click();
  };
  const filters = async () => {
    if (width === 390 && await home.locator('[data-home-filters]').getAttribute('aria-expanded') === 'false') {
      await home.locator('[data-home-filters]').click();
    }
  };
  const showTray = async () => {
    if (width === 390 && await home.locator('[data-home-tray-sheet]').getAttribute('aria-expanded') === 'false') {
      await home.locator('[data-home-tray-sheet]').click();
    }
  };
  const closeTray = async () => {
    if (width === 390 && await home.locator('[data-home-tray-close]').isVisible()) {
      await home.locator('[data-home-tray-close]').click();
    }
  };
  await showDay();
  const dated = dayCell().locator('[data-home-suggestion="suggest-dated"]');
  const undated = home.locator('.dc-tray [data-home-suggestion="suggest-undated"]');
  await dated.waitFor();
  assert.equal(await dated.evaluate((node) => getComputedStyle(node).borderTopStyle), 'dashed');
  await showTray();
  await undated.waitFor();
  await closeTray();
  await filters();
  const tick = home.locator('[data-home-campaign="c0"]');
  const color = await tick.evaluate((node) => node.closest('label').parentElement.style.getPropertyValue('--dc-campaign'));
  assert.equal(await dated.evaluate((node) => node.style.getPropertyValue('--dc-campaign')), color);
  await tick.uncheck();
  assert.equal(await dated.count(), 0);
  assert.equal(await undated.count(), 0);
  await tick.check();
  await home.locator('[data-home-filter="review"]').click();
  assert.equal(await home.locator('[data-home-suggestion]').count(), 0);
  assert.equal(await home.locator('[data-home-filter="review"] .dc-count').textContent(), '0');
  await home.locator('[data-home-filter="all"]').click();
  await dated.locator('[data-suggestion-accept]').click();
  await dayCell().locator('[data-home-post="accepted-draft"]').waitFor();
  await showTray();
  await undated.locator('[data-suggestion-dismiss]').click();
  await undated.waitFor({ state: 'detached' });
  await closeTray();
  const proposed = dayCell().locator('[data-home-slot="proposed-time"]');
  await proposed.locator('[data-slot-accept]').click();
  await proposed.locator('[data-slot-open]').waitFor();
  await proposed.locator('[data-slot-dismiss]').click();
  await proposed.waitFor({ state: 'detached' });

  const addOnDay = async () => {
    await showDay();
    await dayCell().locator('[data-home-new-post]').click();
    const menu = page.locator('[data-calendar-sheet="new-post"]');
    await menu.locator('[name="campaign"]').selectOption('c0');
    return menu;
  };
  await (await addOnDay()).locator('[data-hold-time]').click();
  const hold = page.locator('[data-calendar-sheet="hold-time"]');
  assert.equal(await hold.locator('[name="campaign"]').inputValue(), 'c0');
  await hold.locator('[name="account"]').selectOption('a1');
  await hold.getByRole('button', { name: 'Hold time' }).click();
  const chip = dayCell().locator('[data-home-slot]');
  await chip.locator('[data-slot-open]').click();
  assert.equal(await editor.locator('[data-composer-day]').inputValue(), day);
  await close();
  await chip.getByRole('button', { name: 'Remove' }).click();
  await chip.waitFor({ state: 'detached' });

  for (const kind of ['article', 'video', 'image']) {
    await (await addOnDay()).locator(`[data-new-kind="${kind}"]`).click();
    const intake = page.locator('dialog[data-what-add-modal]');
    await intake.waitFor();
    assert.equal(await intake.locator('[data-intake-context] time').getAttribute('datetime'), day);
    assert.match(await intake.locator('[data-intake-context]').textContent(), /In their own words/);
    assert.equal(await intake.locator(`[data-what-create][data-kind="${kind}"]`).count(), 1);
    await intake.locator('[data-what-modal-close]').click();
    await page.locator('[data-intake-back]').click();
  }

  const campaignless = await addOnDay();
  await campaignless.locator('[name="campaign"]').selectOption('');
  await campaignless.locator('[data-new-kind="video"]').click();
  await page.locator('[data-what-source="create"]').click();
  await page.locator('[data-storyboard]').waitFor();
  assert.match(await page.locator('[data-returning-to]').textContent(), /No campaign/);
  assert.equal(await page.locator('[data-returning-to] time').getAttribute('datetime'), day);
  await page.evaluate(() => window.deskV1JumpTo('home'));

  await dayNew();
  await editor.locator('[data-composer-reuse]').click();
  await page.locator('[data-existing-post="source"]').click();
  assert.equal(await editor.locator('[data-composer-text]').inputValue(), 'Copy this text');
  assert.equal(await editor.locator('[data-composer-day]').inputValue(), day);
  await close();

  await filters();
  await home.locator('[data-home-ask-suggestions]').click();
  const ask = page.locator('[data-calendar-sheet="ask-suggestions"]');
  await ask.locator('[name="campaign"]').selectOption('c0');
  await ask.locator('[name="kind"][value="times"]').uncheck();
  await ask.locator('[data-suggestion-request] button[type="submit"]').click();
  await page.locator('[data-suggestion-connect]').waitFor();
  const chat = writes.findLast((row) => row.path.endsWith('/chat'));
  assert.match(chat.body.message, /^Suggest posts, accounts for this campaign/);
  assert.deepEqual(chat.body.place, { surface: 'calendar', campaign_id: 'c0', piece_id: null });
  await page.locator('[data-suggestion-connect]').click();
  await page.locator('[data-conn-detail="add"]').waitFor();
  await page.evaluate(() => window.deskV1JumpTo('home'));
  await filters();
  await home.locator('[data-home-ask-suggestions]').click();
  await ask.locator('[name="campaign"]').selectOption('');
  await ask.locator('[name="kind"][value="posts"]').uncheck();
  await ask.locator('[name="kind"][value="times"]').uncheck();
  await ask.locator('[data-suggestion-request] button[type="submit"]').click();
  await page.getByText('Suggest accounts for the Desk without a campaign.', { exact: false }).last().waitFor();
  assert.equal(writes.findLast((row) => row.path.endsWith('/chat')).body.place.campaign_id, null);

  await openDesk();
  await filters();
  await home.locator('[data-home-open-campaign="c0"]').click();
  const drawer = page.locator('[data-campaign-drawer]');
  await drawer.waitFor();
  assert.equal(await drawer.getByText('Plan suggestions', { exact: true }).count(), 0);
  assert.equal(await drawer.locator('[data-what-tray], [data-campaign-slot-list]').count(), 0);
  assert.equal(await dated.count(), 0);
  assert.equal(await undated.count(), 0);
  console.log(`PASS Desk suggestions ${width} ${tone}`);
}, { themes: ['warm', 'dark'], oneProject: true, seed, apiFixture });
