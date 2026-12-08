import assert from 'node:assert/strict';
import { day, eachViewport } from './_desk-c11.mjs';

const agent = { ref: 'global:dave', name: 'Dave' };
const version = (id, channelId, publishAt) => ({ id, channelId, publishAt, state: 'drafting' });
const post = (id, body, versions) => ({ id, title: id, kind: 'post', campaignId: null, projectId: 'p0', body, versions, assets: [] });
let sent;

await eachViewport(async ({ width, tone, page, editor, home, close, headerNew, dayNew, pieces, writes }) => {
  const legacy = await page.evaluate(async () => {
    const { missing, savedWhen } = await import('/static/js/desk-v1-post-missing.js');
    return missing({ body: 'Text', account: { platform: 'x' }, ...savedWhen({ publishAt: '2026-12-09' }, new Date('2026-12-09')) });
  });
  assert.deepEqual(legacy, ['time']);
  const dated = home.locator(`[data-home-day="${day}"]`);
  if (width === 390) await home.locator(`[data-home-day-pick="${day}"]`).click();
  assert.match(await dated.locator('[data-home-post="needs-media"] [data-post-missing-card]').innerText(), /media/);
  assert.match(await dated.locator('[data-home-post="too-long"] [data-post-missing-card]').innerText(), /text limit/);
  assert.equal(await dated.locator('[data-home-post="ready"] [data-post-missing-card]').count(), 0);
  await dated.locator('[data-home-post="needs-media"] [data-chip-version]').click();
  await editor.locator('[data-composer-missing]').getByRole('link', { name: 'media' }).click();
  assert.equal(await page.locator(':focus').getAttribute('data-composer-add-media'), '');
  assert.equal(await editor.getByRole('button', { name: 'Ask Dave for a picture' }).count(), 0);
  assert.equal(await editor.getByRole('button', { name: 'Ask Dave for a video' }).count(), 1);
  await close();
  if (width === 390) await home.locator('[data-home-tray-sheet]').click();
  const tray = home.locator('[data-home-tray-post="undated"]');
  assert.equal(await tray.locator('[data-post-missing-card]').innerText(), 'Missing: text, account +2');
  await tray.locator('[data-home-tray-edit]').click();
  const missing = editor.locator('[data-composer-missing]');
  assert.deepEqual(await missing.getByRole('link').allTextContents(), ['text', 'account', 'date', 'time']);
  assert.equal(await missing.getByRole('button', { name: 'Ask Dave to fill account' }).count(), 0);
  assert.equal(await missing.getByRole('button', { name: 'Ask Dave to fill date' }).count(), 0);
  await missing.getByRole('link', { name: 'date' }).click();
  assert.equal(await page.locator(':focus').getAttribute('id'), 'desk-composer-day');
  await missing.getByRole('link', { name: 'account' }).click();
  assert.equal(await page.locator(':focus').getAttribute('data-composer-channel'), 'a0');
  await missing.getByRole('link', { name: 'text' }).click();
  assert.equal(await page.locator(':focus').getAttribute('id'), 'desk-v1-composer-text');
  const chat = page.locator('.desk-v1-agent-window');
  const chatInput = chat.locator('[data-chat-input]');
  await missing.getByRole('button', { name: 'Ask Dave to fill text' }).click();
  assert.equal(await chatInput.inputValue(), 'Write the text for this post.');
  assert.equal(sent.length, 0);
  assert.equal(writes.length, 0);
  await chatInput.press('Enter');
  await editor.locator('[data-agent-text-note]').waitFor();
  assert.equal(sent[0].place.piece_id, 'undated');
  assert.equal(await editor.locator('[data-composer-text]').inputValue(), 'Draft from Dave');
  assert.equal(pieces[0].body, '');
  assert.equal(await page.locator('[data-bar-post-guidance]').innerText(), 'Choose an account for this post.');
  await chat.getByRole('button', { name: 'Close Desk chat' }).click();
  await editor.locator('[data-agent-text-note]').getByRole('button', { name: 'Undo' }).click();
  assert.equal(await editor.locator('[data-composer-text]').inputValue(), '');
  await missing.getByRole('button', { name: 'Ask Dave to fill time' }).click();
  await chatInput.press('Enter');
  await chat.getByRole('button', { name: 'Use 16:20' }).click();
  assert.equal(await editor.locator('[data-composer-hour]').inputValue(), '16:20');
  assert.equal(await editor.locator('[data-composer-day]').inputValue(), '');
  assert.equal(writes.length, 0);
  await chat.getByRole('button', { name: 'Close Desk chat' }).click();
  await close();
  if (width === 390) await home.locator('[data-home-tray-close]').click();
  await dayNew();
  await editor.locator('[data-composer-channel="a0"]').click();
  await editor.locator('[data-composer-text]').fill('Complete, with no title requirement or campaign.');
  assert.equal(await missing.isVisible(), false);
  assert.equal(await page.locator('[data-bar-post-guidance]').isVisible(), false);
  await close();

  // A brand new blank post gets its subject at Send, with its text still in the editor.
  await headerNew();
  const before = writes.length;
  await missing.getByRole('button', { name: 'Ask Dave to fill text' }).click();
  assert.equal(writes.length, before);
  await chatInput.press('Enter');
  await editor.locator('[data-agent-text-note]').waitFor();
  const created = pieces.at(-1);
  assert.equal(sent.at(-1).place.piece_id, created.id);
  assert.equal(created.body, '');
  assert.equal(await editor.evaluate((node) => node.scrollWidth > node.clientWidth), false);
  console.log(`PASS missing fields and inline Ask at ${width}px ${tone}`);
}, {
  oneProject: true, themes: ['warm', 'dark'],
  setUp({ projects, pieces }) {
    sent = [];
    projects[0].presence.desk_agent = agent.ref;
    const at = `${day}T20:00:00.000Z`;
    pieces.push(post('undated', '', []), post('needs-media', 'Text', [version('v1', 'a3', at)]),
      post('too-long', 'a'.repeat(281), [version('v2', 'a0', at)]), post('ready', 'Text', [version('v3', 'a0', at)]));
    return ({ path, req, json }) => {
      if (path === '/api/characters') return json([{ scope: 'global', name: 'dave', agent_name: 'Dave' }]);
      if (path.endsWith('/chat/read')) return json({ agent, thread: [] });
      if (path.endsWith('/chat')) {
        const data = req.postDataJSON();
        sent.push(data);
        const edit = data.message.includes('time of day') ? { field: 'time', value: '16:20' } : { field: 'text', value: 'Draft from Dave' };
        return json({ agent, edit, turns: [{ id: `agent-${sent.length}`, role: 'agent', text: 'A suggestion', place: data.place }] });
      }
    };
  },
});
