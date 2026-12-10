#!/usr/bin/env node
// A sent Desk message shows once: one field, a pending message while the server is
// held, then either the saved turn or the text back in the field.
// MC_PENDING_SHOTS=<dir> also writes screenshots of the wait and the reply.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { workspaceFromFixtures } from './desk-v1-fixture-api.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const chatPath = '/api/desk/projects/clayrune/chat';
const characters = [{ scope: 'global', name: 'claydo', agent_name: 'Claydo', avatar: 'fig:claydo' }];
const question = "what action is this waiting on? I'd like to push this forward";
const home = { surface: 'home', campaign_id: null, piece_id: null };
const shots = process.env.MC_PENDING_SHOTS && resolve(process.env.MC_PENDING_SHOTS);

async function run(width, height) {
  const phone = width === 390;
  const context = await chromium.launchPersistentContext('', {
    viewport: { width, height }, isMobile: phone, hasTouch: phone,
  });
  try {
    const page = context.pages()[0];
    page.setDefaultTimeout(8000);
    const workspace = workspaceFromFixtures();
    const thread = [{ id: 'initial', role: 'agent', agent: 'Claydo', text: 'I can help plan your next campaign.', place: home }];
    const posts = [], errors = [];
    // Every send is held here until the test says how the server answers.
    let answer, readRef = 'global:claydo';
    page.on('pageerror', (error) => errors.push(error.message));
    await page.addInitScript(() => localStorage.setItem('mc_tone', 'warm'));
    await page.route('**/*', async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      const json = (body, status = 200) => route.fulfill({ json: body, status });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      if (path === '/api/avatars/claydo' || path === '/assets/claydo-idle.webp') return route.fulfill({ contentType: 'image/webp',
        body: readFileSync(resolve(root, path.startsWith('/api') ? 'assets/avatars/claydo.webp' : 'assets/claydo-idle.webp')) });
      if (path === '/api/config') return json({ desk_v1_live: true });
      if (path === '/api/characters') return json(characters);
      if (path === '/api/projects') return json(workspace.projects.map((row) => ({ ...row, status: 'active', activity_log: [], backlog: [] })));
      if (path === '/api/desk/workspace') return json(workspace);
      if (path === `${chatPath}/read`) return json({ agent: { ref: readRef, name: 'Claydo' }, thread });
      if (path === chatPath) {
        const body = request.postDataJSON();
        posts.push(body);
        const { status = 200, saved } = await new Promise((release) => { answer = release; });
        const mine = { id: `user-${posts.length}`, role: 'user', text: body.message, place: body.place };
        if (status !== 200) {
          if (saved) thread.push(mine);
          return json({ error: 'The engine is unavailable.' }, status);
        }
        const turns = [mine, { id: `agent-${posts.length}`, role: 'agent', agent: 'Claydo',
          text: 'It is waiting for your approval.', place: body.place }];
        thread.push(...turns);
        return json({ agent: { ref: readRef, name: 'Claydo' }, turns });
      }
      if (path.startsWith('/api/desk/') && request.method() === 'GET') return json({ thread: [], library: [] });
      return route.abort();
    });

    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    const row = page.locator('.desk-v1-agent-bar');
    const popup = page.locator('.desk-v1-agent-window');
    const latest = row.locator('[data-bar-latest]');
    const barInput = row.locator('[data-bar-message]');
    const input = popup.locator('[data-chat-input]');
    const send = popup.locator('[data-chat-send]');
    const pending = popup.locator('.desk-v1-agent-window-thread p[data-pending]');
    const said = (text) => popup.locator('.desk-v1-agent-window-thread p[data-role="user"]').filter({ hasText: text });
    const notice = (text) => popup.locator('[data-chat-status]').filter({ hasText: text }).waitFor();
    const fields = () => page.locator('[aria-label="Message the Desk agent"]:visible').count();
    const close = async () => {
      await popup.getByRole('button', { name: 'Close Desk chat' }).click();
      await popup.waitFor({ state: 'hidden' });
    };
    const held = async (count) => {
      for (let i = 0; i < 100 && posts.length < count; i++) await page.waitForTimeout(20);
      assert.equal(posts.length, count);
    };
    // The window is docked to the bar, so wait for it to settle after a bar resize.
    const docked = () => page.waitForFunction(() => Math.abs(
      document.querySelector('.desk-v1-agent-window').getBoundingClientRect().bottom
      - document.querySelector('.desk-v1-agent-bar').getBoundingClientRect().top) <= 1);
    const shot = async (name) => {
      if (!shots) return;
      mkdirSync(shots, { recursive: true });
      await docked();
      await page.screenshot({ path: resolve(shots, `pending-send-${name}-${width}.png`), animations: 'disabled' });
    };
    // Before the answer: empty field, the message once, marked, and no second send.
    const waiting = async (text, count) => {
      await held(count);
      await pending.waitFor();
      assert.equal(await input.inputValue(), '');
      assert.equal(await said(text).count(), 1);
      assert.equal(await pending.locator('small').innerText(), 'Sending…');
      assert.equal(await send.isDisabled(), true);
      await input.press('Enter');
      assert.equal(posts.length, count);
      assert.equal(await fields(), 1);
    };
    const returned = async (text) => {
      assert.equal(await input.inputValue(), text);
      assert.equal(await pending.count(), 0);
    };

    await row.locator('[data-bar-project]').selectOption('clayrune');
    await latest.filter({ hasText: 'I can help plan your next campaign.' }).waitFor();

    // One field at a time, and the unsent draft travels with it.
    await barInput.fill('half a thought');
    assert.equal(await fields(), 1);
    await latest.click();
    await popup.waitFor();
    assert.equal(await row.locator('form').isVisible(), false);
    // On a phone the bar's agent row steps aside while the chat is open (one agent row on screen).
    assert.equal(await row.locator('[data-bar-identity]').isVisible(), !phone);
    assert.equal(await fields(), 1);
    assert.equal(await input.inputValue(), 'half a thought');
    await docked();
    await close();
    assert.equal(await barInput.inputValue(), 'half a thought');
    assert.equal(await fields(), 1);

    // Sent from the closed bar: it empties, and the window shows the message pending.
    await barInput.fill('from the bar');
    await barInput.press('Enter');
    await held(1);
    assert.equal(await barInput.inputValue(), '');
    await latest.click();
    await waiting('from the bar', 1);
    answer({});
    await popup.getByText('It is waiting for your approval.').waitFor();
    assert.equal(await said('from the bar').count(), 1);
    assert.equal(await pending.count(), 0);

    // A successful send, with the context line from the report on screen.
    await latest.evaluate((node, place) => window.DeskV1AgentBar.openDraft(node,
      { title: 'Three likes (extra film: the whole way)', place }), home);
    await input.fill(question);
    await send.click();
    await waiting(question, 2);
    assert.equal(await popup.locator('[data-chat-about]').isVisible(), true);
    await shot('waiting');
    answer({});
    await said(question).and(page.locator(':not([data-pending])')).waitFor();
    assert.equal(await said(question).count(), 1);
    assert.equal(await pending.count(), 0);
    assert.equal(await input.inputValue(), '');
    await shot('reply');

    // Refused: out of the conversation, back in the field.
    await input.fill('refuse me');
    await input.press('Enter');
    await waiting('refuse me', 3);
    answer({ status: 403 });
    await notice('Message refused. The engine is unavailable.');
    await returned('refuse me');
    assert.equal(await said('refuse me').count(), 0);
    assert.equal(await popup.locator('[data-chat-feedback]').evaluate((node) => node.getBoundingClientRect().height > 8), true);

    // A context prompt arriving mid-send does not refill the field or lose the message.
    await input.fill('keep me');
    await input.press('Enter');
    await waiting('keep me', 4);
    await latest.evaluate((node, place) => window.DeskV1AgentBar.openDraft(node,
      { title: 'A post', place, prompt: 'Write the text for this post.' }), home);
    assert.equal(await input.inputValue(), '');
    answer({ status: 502 });
    await notice('Message failed.');
    await returned('keep me');

    // Failed, the Desk agent changed before Retry: nothing is sent, nothing is lost.
    await input.fill('who are you now');
    await input.press('Enter');
    await held(5);
    answer({ status: 502 });
    await notice('Message failed.');
    readRef = 'global:someone-else';
    await send.filter({ hasText: 'Retry' }).click();
    await notice('Message refused. The Desk agent changed.');
    await returned('who are you now');
    assert.equal(await said('who are you now').count(), 0);
    assert.equal(posts.length, 5);
    readRef = 'global:claydo';

    // Failed after the server saved it: Retry finds it and does not post twice.
    await input.fill('recorded once');
    await input.press('Enter');
    await held(6);
    answer({ status: 502, saved: true });
    await notice('Message failed.');
    await returned('recorded once');
    assert.equal(await said('recorded once').count(), 0);
    await send.filter({ hasText: 'Retry' }).click();
    await notice('Your message was saved.');
    await returned('');
    assert.equal(await said('recorded once').count(), 1);
    assert.equal(posts.length, 6);

    assert.deepEqual(errors, []);
    console.log(`PASS ${width}px: one field, pending message before the reply, shown once after, text back on failure, no double post`);
  } finally {
    await context.close();
  }
}

await run(1440, 900);
await run(390, 844);
