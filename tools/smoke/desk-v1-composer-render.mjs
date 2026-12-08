import assert from 'node:assert/strict';
import { day, eachViewport } from './_desk-c11.mjs';

const agent = { ref: 'global:dave', name: 'Dave' };
const arm = 'smoke-only-passcode';
const at = `${day}T20:00:00.000Z`;
const models = ['image', 'video'].map((kind) => ({ model_id: kind, kind, label: `Fixture ${kind}`, status: 'stable' }));
let renders, quoteCalls, boards, fail;

await eachViewport(async ({ width, tone, page, editor, home, pieces }) => {
  const card = home.locator('[data-home-post="render-post"]');
  if (width === 390) await home.locator(`[data-home-day-pick="${day}"]`).click();
  await card.locator('[data-chip-version]').click();
  const chat = page.locator('.desk-v1-agent-window');
  const modal = page.locator('[data-modal-id^="__human-proof-"]');
  const engine = editor.locator('[data-composer-render-engine]');
  const render = engine.locator('[data-eng-render-btn]');
  const result = editor.locator('[data-composer-render-result]');

  async function price(kind) {
    const name = kind === 'image' ? 'picture' : 'video';
    await editor.getByRole('button', { name: `Ask Dave for a ${name}`, exact: true }).click();
    assert.match(await chat.locator('[data-chat-input]').inputValue(), new RegExp(name));
    await chat.locator('[data-chat-input]').press('Enter');
    await chat.getByRole('button', { name: 'Use prompt in Media' }).last().click();
    await chat.getByRole('button', { name: 'Close Desk chat' }).click();
    assert.equal(await editor.locator('[data-composer-render-brief] textarea').inputValue(), 'A tree on the Floor.');
    await editor.getByRole('button', { name: 'Show price' }).click();
    await engine.getByText('$0.25', { exact: true }).waitFor().catch(async (error) => {
      throw new Error(await editor.locator('.desk-v1-composer-render').innerText(), { cause: error });
    });
  }

  async function confirm(amount = '$0.25') {
    await render.click();
    await modal.waitFor();
    assert.ok((await modal.innerText()).includes(amount));
    await modal.locator('input').fill(arm);
    await modal.locator('.btn-add').click();
    await modal.waitFor({ state: 'detached' });
  }

  const first = width === 1440 ? 'image' : 'video';
  await price(first);
  assert.equal(renders.length, 0);
  assert(quoteCalls.length >= 1);
  await render.click();
  await modal.waitFor();
  await modal.getByRole('button', { name: 'Cancel' }).click();
  await modal.waitFor({ state: 'detached' });
  assert.equal(renders.length, 0);
  assert.equal(pieces[0].versions[0].state, 'approved');
  await confirm();
  if (first === 'image') {
    await engine.getByText('$0.3', { exact: true }).waitFor();
    assert.equal(renders.length, 0, 'a higher price spends nothing until it is confirmed');
    await confirm('$0.3');
  }
  await engine.locator('[data-eng-render-status][data-status="rendering"]').waitFor();
  await result.waitFor();
  await editor.locator('[data-composer-media-assets] [data-pmed-open]').waitFor();
  assert.equal(pieces[0].versions[0].state, 'needs_review');
  assert.equal(pieces[0].assets.length, 1);
  assert.equal(renders[0].shown_total, first === 'image' ? 0.3 : 0.25);
  if (first === 'video') assert.equal(boards.get(renders[0].owner.id).post_id, pieces[0].id);
  else assert.equal(renders[0].desk.piece_id, pieces[0].id);
  await result.getByRole('button', { name: 'Open in Studio' }).click();
  await page.locator('[data-studio-create]').waitFor();
  await page.evaluate(() => window.deskV1Back());
  await result.getByRole('button', { name: 'Undo' }).click();
  await result.waitFor({ state: 'detached' });
  assert.equal(pieces[0].assets.length, 0);

  fail = true;
  await price(first === 'image' ? 'video' : 'image');
  await confirm();
  await engine.getByText('Fixture engine refused the render.', { exact: true }).waitFor();
  assert.equal(pieces[0].assets.length, 0);
  assert.equal(await result.count(), 0);
  assert.equal(await editor.evaluate((node) => node.scrollWidth > node.clientWidth), false);
  console.log(`PASS in-place Studio quote, confirm, progress, ${first} attachment, review, undo and failure at ${width}px ${tone}`);
}, {
  oneProject: true, themes: ['warm', 'dark'],
  setUp({ projects, accounts, pieces }) {
    renders = []; quoteCalls = []; boards = new Map(); fail = false;
    let next = 0;
    const jobs = new Map();
    projects[0].presence.desk_agent = agent.ref;
    accounts[4].capability = 'assisted';
    const post = { id: 'render-post', title: 'Render post', kind: 'post', projectId: 'p0', campaignId: null, body: 'Text', assets: [],
      versions: [{ id: 'v1', channelId: 'a4', state: 'approved', publishAt: at, approved: { by: 'human' } }] };
    pieces.push(post);
    return ({ path, method, req, json }) => {
      const studio = path.match(/^\/api\/desk\/studio\/([^/]+)\/storyboard$/);
      const chat = path.match(/^\/api\/desk\/projects\/[^/]+\/chat(\/read)?$/);
      if (path === '/api/characters') return json([{ scope: 'global', name: 'dave', agent_name: 'Dave' }]);
      if (chat?.[1]) return json({ agent, thread: [] });
      if (chat) {
        const { message, place } = req.postDataJSON();
        const field = message.includes('picture') ? 'image_prompt' : 'video_prompt';
        return json({ agent, turns: [{ id: `agent-${++next}`, role: 'agent', text: 'Here is a prompt.', place }],
          edit: { field, value: 'A tree on the Floor.' } });
      }
      if (path === '/api/desk/pieces') return json(pieces);
      if (method === 'DELETE' && path.includes('/assets/')) {
        post.assets = post.assets.filter((row) => row.id !== path.split('/').at(-1));
        return json(post);
      }
      if (studio && method === 'PUT') {
        const board = { ...req.postDataJSON(), rev: 1 };
        boards.set(studio[1], board);
        return json(board);
      }
      if (studio) return json(boards.get(studio[1]));
      if (path === '/api/desk/engines') return json({ engines: [{ id: 'fixture', label: 'Fixture engine', connected: { ready: true }, models }] });
      if (path.endsWith('/estimate')) {
        quoteCalls.push(req.postDataJSON());
        return json({ estimate: { usd: 0.25 }, plan: { clips: 1 }, refusal: null });
      }
      if (/\/engines\/(jobs|renders)$/.test(path) && method === 'POST') {
        const body = req.postDataJSON();
        assert.equal(body.passcode, arm);
        const isVideo = path.endsWith('/renders');
        if (!isVideo && !fail && body.shown_total === 0.25) {
          return json({ code: 'render_price_changed', error: 'The picture price changed.', estimate: { usd: 0.3 }, refusal: null }, 409);
        }
        renders.push(body);
        const key = isVideo ? 'render' : 'job';
        const id = `${key}-${++next}`;
        const job = { [`${key}_id`]: id, kind: isVideo ? 'video' : 'image', status: 'rendering', progress: { ready: 0, total: 1 } };
        jobs.set(id, { job, key, itemId: body.owner?.id });
        return json({ [key]: job }, 201);
      }
      if (path.endsWith('/renders')) return json({ render: null });
      const read = path.match(/\/engines\/(?:jobs|renders)\/([^/]+)$/);
      if (read) {
        const { job, key, itemId } = jobs.get(read[1]);
        if (fail) return json({ [key]: { ...job, status: 'failed', failure: { message: 'Fixture engine refused the render.' } } });
        const media = job.kind === 'image' ? 'picture.png' : 'video.mp4';
        const asset = { id: 'generated', kind: job.kind, title: media, path: `desk/library/${media}`, studioItem: itemId || media };
        if (!post.assets.length) post.assets.push(asset);
        post.versions[0].state = 'needs_review';
        post.versions[0].approved = null;
        return json({ [key]: { ...job, status: 'ready', outputs: [{ path: asset.path, attached_to: post.id }] } });
      }
    };
  },
});
