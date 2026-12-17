import assert from 'node:assert/strict';
import test from 'node:test';
import { liveAgentFixtures } from './_live-agent-fixtures.js';

const BASE = 'http://unused.invalid';
const PREFIX = '/api/project/smoke/agent';

async function setup(dispatchReply) {
  const posts = [];
  const fixtures = await liveAgentFixtures(BASE, 'smoke', async (url, options) => {
    const path = url.slice(BASE.length);
    if (path === PREFIX + '/status') return Response.json({ sessions: [{ session_id: 'live' }] });
    if (path === PREFIX + '/log?view=list') return Response.json([{ session_id: 'saved' }]);
    posts.push([path, JSON.parse(options.body)]);
    return Response.json(path.endsWith('/dispatch') ? dispatchReply : { ok: true });
  });
  return { fixtures, posts };
}

test('existing and invalid dispatch IDs never become stop targets', async () => {
  const { fixtures, posts } = await setup();
  for (const sid of ['live', 'saved']) {
    assert.throws(() => fixtures.recordDispatch({ ok: true, session_id: sid }), /existing session/);
    await assert.rejects(fixtures.stop(sid), /unowned session/);
  }
  assert.throws(() => fixtures.recordDispatch({
    ok: true, session_id: 'reopened-after-snapshot', reopened_lead: true,
  }), /existing session/);
  assert.throws(() => fixtures.recordDispatch({ ok: true }), /successful session ID/);
  assert.deepEqual(posts, []);
});

test('stop uses the fresh ID returned by the agent-sourced fixture dispatch', async () => {
  const { fixtures, posts } = await setup({ ok: true, session_id: 'fresh' });
  const sid = await fixtures.dispatch({ task: 'fixture', model: 'haiku' });
  assert.throws(() => fixtures.recordDispatch({ ok: true, session_id: sid }), /existing session/);
  await fixtures.stop(sid);
  assert.deepEqual(posts, [
    [PREFIX + '/dispatch', { task: 'fixture', model: 'haiku', source: 'agent' }],
    [PREFIX + '/stop', { session_id: 'fresh' }],
  ]);
});

test('a failed session snapshot denies fixture setup', async () => {
  await assert.rejects(liveAgentFixtures(BASE, 'smoke', async () =>
    Response.json({ error: 'unavailable' }, { status: 503 })), /HTTP 503/);
  await assert.rejects(liveAgentFixtures(BASE, 'smoke', async () =>
    Response.json({})), /session list is missing/);
});
