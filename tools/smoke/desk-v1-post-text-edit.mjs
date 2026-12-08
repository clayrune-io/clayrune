#!/usr/bin/env node
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { workspaceFromFixtures } from './desk-v1-fixture-api.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const title = 'A morning on the Floor';
const original = 'First draft.\n\nThe Desk keeps track of each post.';
const revised = 'Start the day on the Floor.\n\nSee what your agents are working on, then open the Desk to draft the next post.';
const literal = '<img src=x onerror="window.postTextExecuted=true">\n[file:C:/example]';
const askSelector = '.desk-v1-agent-button';
const popupSelector = '.desk-v1-agent-window';
const noteSelector = '[data-agent-text-note]';
const composerText = '[data-composer-text]';
const pieceText = '[data-piece-copy-text]';
const composerActions = '[data-composer-save], [data-composer-review]';
const deskSelector = '.modal-window[data-modal-id="__desk"]';
const notSaved = 'Not saved yet. Save to keep this text.';
const second = 'A shorter second proposal.';
const typed = ' My own ending.';

async function withDesk(width, height, body, { standalone = false } = {}) {
  const phone = width === 390;
  const context = await chromium.launchPersistentContext('', {
    viewport: { width, height }, isMobile: phone, hasTouch: phone, timezoneId: 'America/Los_Angeles',
  });
  try {
    const page = context.pages()[0];
    page.setDefaultTimeout(6000);
    const workspace = workspaceFromFixtures();
    const campaign = workspace.campaigns.find((row) => row.id === 'camp-1');
    campaign.plan.end = { date: '2026-12-31' };
    campaign.startedAt = '2026-11-08T12:00:00-08:00';
    campaign.approval = null;
    const post = { id: 'b4-post', campaignId: standalone ? null : campaign.id, projectId: campaign.projectId, kind: 'post', title, body: original, assets: [],
      versions: [{ id: 'b4-version', channelId: 'ch-x-ron', state: 'drafting', publishAt: '2026-12-07T12:00:00-08:00' }] };
    workspace.pieces.unshift(post);
    const pieceUrl = `/api/desk/pieces/${post.id}`;
    const agent = { ref: 'global:claydo', name: 'Claydo' };
    const errors = [], questions = [], writes = [], thread = [];
    const reply = { text: revised };
    page.on('pageerror', (error) => errors.push(error.message));
    await page.clock.setFixedTime(new Date('2026-12-07T09:00:00-08:00'));
    await page.addInitScript(() => localStorage.setItem('mc_tone', 'warm'));
    await page.route('**/*', (route) => {
      const req = route.request(), path = new URL(req.url()).pathname, method = req.method();
      const json = (body) => route.fulfill({ json: body });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      if (path === '/api/avatars/claydo' || path === '/assets/claydo-idle.webp') return route.fulfill({
        contentType: 'image/webp', body: readFileSync(resolve(root, 'assets/avatars/claydo.webp')),
      });
      if (path === '/api/config') return json({ desk_v1_live: true, user_timezone: 'America/Los_Angeles' });
      if (path === '/api/characters') return json([{ scope: 'global', name: 'claydo', agent_name: 'Claydo', avatar: 'fig:claydo' }]);
      if (path === '/api/projects') return json(workspace.projects.map((row) => ({ ...row, status: 'active', activity_log: [], backlog: [] })));
      if (path === '/api/desk/workspace') return json(workspace);
      if (/^\/api\/desk\/projects\/[^/]+\/chat(\/read)?$/.test(path)) {
        if (path.endsWith('/read')) return json({ agent, thread });
        const question = req.postDataJSON();
        questions.push(question);
        assert.equal(question.place.piece_id, post.id);
        const turns = [
          { id: `user-${questions.length}`, role: 'user', text: question.message, place: question.place },
          { id: `reply-${questions.length}`, role: 'agent', agent: agent.name, text: `Proposed new text for ${title}`, place: question.place },
        ];
        thread.push(...turns);
        return json({ agent, turns, edit: { field: 'text', value: reply.text } });
      }
      if (path === pieceUrl && method === 'PATCH') {
        const body = req.postDataJSON();
        writes.push(body);
        Object.assign(post, body);
        return json(post);
      }
      if (path.startsWith('/api/desk/') && method === 'GET') return json({ thread: [], library: [] });
      return route.abort();
    });

    const popup = page.locator(popupSelector);
    const chatInput = popup.locator('[data-chat-input]');
    const close = () => popup.getByRole('button', { name: 'Close Desk chat' }).click();
    const ask = async (button, text) => {
      await button.click();
      await chatInput.fill(text);
      await chatInput.press('Enter');
    };
    const nav = (route, params = {}) => page.evaluate(([name, args]) => window.deskV1Nav(name, args), [route, params]);
    const args = { campaignId: campaign.id, familyId: post.id };

    async function checkEdit(selector, value, actions) {
      const note = page.locator(noteSelector);
      await note.getByText('Written by Claydo', { exact: true }).waitFor();
      await note.getByRole('button', { name: 'Undo' }).waitFor();
      const input = page.locator(selector);
      assert.equal(await input.inputValue(), value);
      assert.match(await input.evaluate((node) => getComputedStyle(node).borderTopColor), /^rgb\(114, 84, 168\)$/);
      const geometry = { popupSelector, noteSelector, selector, actions };
      try {
        await page.waitForFunction(({ popupSelector, noteSelector, selector, actions }) => {
          const chat = document.querySelector(popupSelector).getBoundingClientRect();
          const body = document.querySelector('#desk-v1-body').getBoundingClientRect();
          const nodes = [...document.querySelectorAll(`${noteSelector}, ${selector}, ${actions}`)];
          return chat.height > 0 && nodes.every((node) => {
            const r = node.getBoundingClientRect();
            const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
            return r.top >= body.top - 1 && r.bottom <= body.bottom + 1 && node.contains(hit)
              && (r.right <= chat.left || r.left >= chat.right || r.bottom <= chat.top + 1 || r.top >= chat.bottom);
          });
        }, geometry);
      } catch (error) {
        console.dir(await page.evaluate((selectors) => ['#desk-v1-body', ...Object.values(selectors)]
          .map((key) => [key, [...document.querySelectorAll(key)].map((el) => el.getBoundingClientRect().toJSON())]), geometry), { depth: 5 });
        throw error;
      }
    }

    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    await page.locator('[data-home-new-post=""]').waitFor();
    const crumb = page.locator(`[data-modal-id="__desk"] > .modal-content > .modal-header > ${askSelector}`);
    await body({ page, phone, width, post, writes, errors, questions, reply, popup, chatInput, close, ask, nav, args, checkEdit, crumb });
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}

async function mainFlow({ page, width, post, writes, questions, reply, popup, chatInput, close, ask, nav, args, checkEdit, crumb }) {
    await nav('composer', args);
    const text = page.locator(composerText);
    const earlier = '\n  Earlier unsaved typing.\n\nWith spaces.  ';
    await text.fill(earlier);
    await ask(crumb, 'Write a stronger opening');
    await checkEdit(composerText, revised, composerActions);
    assert.equal(questions.at(-1).place.surface, 'composer');
    assert.deepEqual(writes, []);
    const line = popup.getByText(`Wrote text in ${title}`, { exact: false });
    await line.waitFor();
    await page.waitForFunction((label) => {
      const history = document.querySelector('.desk-v1-agent-window-thread');
      const reply = [...history.children].find((node) => node.textContent.includes(label));
      return reply?.getBoundingClientRect().bottom <= history.getBoundingClientRect().bottom + 1;
    }, `Wrote text in ${title}`);
    await page.screenshot({ path: resolve(root, `docs/desk_v1/screens/post-text-edit-${width}.png`), animations: 'disabled' });
    await page.locator(noteSelector).getByRole('button', { name: 'Undo' }).click();
    assert.equal(await text.inputValue(), earlier);
    await page.locator(noteSelector).getByText('Text restored', { exact: true }).waitFor();

    await close();
    reply.text = literal;
    await ask(crumb, 'Rewrite this post literally');
    await popup.getByRole('button', { name: 'Put it in the post' }).click();
    await checkEdit(composerText, literal, composerActions);
    assert.equal(await page.evaluate(() => window.postTextExecuted), undefined);
    assert.equal(await page.locator('img[src="x"]').count(), 0);
    await page.locator('[data-composer-save]').click();
    await page.locator(noteSelector).waitFor({ state: 'hidden' });
    assert.deepEqual(writes, [{ body: literal }]);

    await close();
    await nav('home');
    const calendarAsk = page.locator(`[data-home-post="${post.id}"] ${askSelector}`).first();
    reply.text = revised;
    await ask(calendarAsk, 'Rewrite the post from this calendar card');
    const open = popup.getByRole('button', { name: 'Open the post to see it' });
    await open.waitFor();
    assert.equal(await text.count(), 0);
    assert.equal(post.body, literal);
    assert.deepEqual(writes, [{ body: literal }]);
    await nav('composer', args);
    assert.equal(await text.inputValue(), literal);
    assert.equal(await page.locator(noteSelector).count(), 0);
    await nav('home');
    await open.click();
    await checkEdit(composerText, revised, composerActions);
    await close();
    await nav('home');
    await page.getByRole('button', { name: 'Discard' }).click();
    await nav('composer', args);
    assert.equal(await text.inputValue(), literal, 'Discard returns to the saved text');
    assert.equal(await page.locator(noteSelector).count(), 0);
    assert.deepEqual(writes, [{ body: literal }]);

    await nav('piece', args);
    await ask(crumb, 'Rewrite the post from the piece page');
    await checkEdit(pieceText, revised, '[data-piece-copy-save]');
    await page.locator(pieceText).focus();
    await chatInput.focus();
    assert.deepEqual(writes, [{ body: literal }], 'blur may not save an agent draft');
    await page.locator('[data-piece-copy-save]').click();
    await page.locator(noteSelector).waitFor({ state: 'hidden' });
    assert.deepEqual(writes, [{ body: literal }, { body: revised }]);
}

// One named check per way a person's typing used to be lost.
async function startOn({ page, reply, ask, nav, args, crumb, close }, route, selector) {
  await nav(route, args);
  await page.locator(selector).waitFor();
  reply.text = revised;
  await ask(crumb, 'Rewrite this post');
  await page.locator(noteSelector).waitFor();
  assert.equal(await page.locator(selector).inputValue(), revised);
  await close();
}
const typeMore = async (page, selector, words) => {
  await page.locator(selector).focus();
  await page.keyboard.press('Control+End');
  await page.keyboard.type(words);
};
const noteButton = (page, name) => page.locator(noteSelector).getByRole('button', { name, exact: true });
const editors = [['composer', composerText, '[data-composer-status]'], ['piece', pieceText, '[data-piece-copy-status]']];

const checks = {
  async 'undo-keeps-later-typing'(env) {
    const { page, writes } = env;
    await startOn(env, 'composer', composerText);
    const text = page.locator(composerText);
    await typeMore(page, composerText, typed);
    await noteButton(page, 'Undo').click();
    assert.equal(await text.inputValue(), original);
    await page.locator(noteSelector).getByText('Text restored', { exact: true }).waitFor();
    await noteButton(page, 'Put it back').click();
    assert.equal(await text.inputValue(), revised + typed);
    await page.locator(noteSelector).getByText('Written by Claydo', { exact: true }).waitFor();
    assert.deepEqual(writes, []);
  },

  async 'piece-autosave-keeps-put-it-back'(env) {
    const { page, writes, chatInput } = env;
    await startOn(env, 'piece', pieceText);
    const text = page.locator(pieceText);
    await typeMore(page, pieceText, typed);
    await noteButton(page, 'Undo').click();
    await typeMore(page, pieceText, ' Added after Undo.');
    await text.blur(); // the ordinary autosave
    await page.waitForFunction((s) => document.querySelector(s).textContent === 'Saved', '[data-piece-copy-status]');
    assert.deepEqual(writes, [{ body: original + ' Added after Undo.' }]);
    await noteButton(page, 'Put it back').click();
    assert.equal(await text.inputValue(), revised + typed);
    await noteButton(page, 'Undo').click();
    assert.equal(await text.inputValue(), original + ' Added after Undo.');
    assert.equal(writes.length, 1, 'agent text is never autosaved');
  },

  async 'second-proposal-waits'(env) {
    const { page, writes, reply, popup, ask, crumb } = env;
    await startOn(env, 'composer', composerText);
    const text = page.locator(composerText);
    await typeMore(page, composerText, typed);
    reply.text = second;
    await ask(crumb, 'Try again');
    const put = popup.getByRole('button', { name: 'Put it in the post' });
    await put.waitFor();
    assert.equal(await text.inputValue(), revised + typed, 'arrival may not replace edited text');
    await put.click();
    assert.equal(await text.inputValue(), second);
    await noteButton(page, 'Undo').click();
    assert.equal(await text.inputValue(), revised + typed);
    assert.deepEqual(writes, []);
  },

  async 'status-line-says-not-saved'(env) {
    const { page, writes } = env;
    for (const [route, selector, status] of editors) {
      await startOn(env, route, selector);
      const line = page.locator(status);
      assert.equal(await line.textContent(), notSaved, route);
      await typeMore(page, selector, typed);
      assert.equal(await line.textContent(), notSaved, route);
      await page.locator(route === 'composer' ? '[data-composer-save]' : '[data-piece-copy-save]').click();
      await page.waitForFunction((s) => document.querySelector(s).textContent === 'Saved', status);
      Object.assign(env.post, { body: original }); // the next page starts from the same saved text
      await page.evaluate(() => window.DeskV1Store.load({ force: true }));
    }
    assert.equal(writes.length, 2);
  },

  async 'leaving-asks-keep-or-discard'(env) {
    const { page, phone, writes, nav, args } = env;
    const sheet = page.getByRole('dialog', { name: 'Text not saved' });
    const keep = sheet.getByRole('button', { name: 'Keep editing', exact: true });
    const discard = sheet.getByRole('button', { name: 'Discard', exact: true });
    const reloadHeld = () => page.evaluate(() => {
      const event = new Event('beforeunload', { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    });
    await nav('home');
    assert.equal(await reloadHeld(), false);
    for (const [route, selector] of editors) {
      await startOn(env, route, selector);
      const text = page.locator(selector);
      await typeMore(page, selector, typed);
      assert.equal(await reloadHeld(), true, `${route}: reload`);
      const leaves = {
        back: () => page.locator('.desk-v1-back').click(),
        jump: () => page.evaluate(() => window.deskV1JumpTo('home')),
        close: () => page.evaluate(() => window.closeModalById('__desk')),
        escape: () => page.keyboard.press('Escape'),
        ...(phone ? { 'phone back': () => page.evaluate(() => history.back()) } : {}),
      };
      // Twice round, so a refused close can be refused again.
      for (const [how, leave] of [...Object.entries(leaves), ...Object.entries(leaves)]) {
        await leave();
        await keep.click({ timeout: 2000 }).catch((e) => { throw new Error(`${route} ${how}: no ask (${e.message.split('\n')[0]})`); });
        assert.equal(await text.inputValue(), revised + typed, `${route} ${how}: Keep editing`);
      }
      await page.locator(`${deskSelector} .modal-close`).click();
      await discard.click();
      await page.locator(deskSelector).waitFor({ state: 'detached' });
      assert.equal(await reloadHeld(), false);
      await page.evaluate(() => window.sidebarNav('social'));
      await page.locator('[data-home-new-post=""]').waitFor();
      await nav(route, args);
      assert.equal(await text.inputValue(), original, `${route}: Discard`);
      assert.equal(await page.locator(noteSelector).count(), 0);
      await nav('home');
    }
    await startOn(env, 'composer', composerText);
    await page.locator('.desk-v1-back').click();
    await discard.click();
    await page.locator(composerText).waitFor({ state: 'detached' });
    assert.deepEqual(writes, []);
  },

  async 'reopen-keeps-written-by'(env) {
    const { page, writes, nav, args } = env;
    for (const [route, selector] of editors) {
      await startOn(env, route, selector);
      await nav(route, args); // the same post opened again: nothing is left behind, so no ask
      await page.locator(noteSelector).getByText('Written by Claydo', { exact: true }).waitFor();
      assert.equal(await page.locator(selector).inputValue(), revised);
      await noteButton(page, 'Undo').click();
      assert.equal(await page.locator(selector).inputValue(), original);
      await nav('home');
    }
    assert.deepEqual(writes, []);
  },
};

async function standaloneFlow({ page, post, ask, popup, checkEdit, questions, writes }) {
  const calendarAsk = page.locator(`[data-home-post="${post.id}"] ${askSelector}`).first();
  await ask(calendarAsk, 'Rewrite this standalone post');
  await popup.getByRole('button', { name: 'Open the post to see it' }).click();
  await checkEdit(composerText, revised, composerActions);
  assert.equal(questions[0].place.campaign_id, null);
  assert.equal(questions[0].place.piece_id, post.id);
  assert.deepEqual(writes, [], 'agent proposals remain unsaved');
  await page.locator('[data-composer-save]').click();
  await page.locator(noteSelector).waitFor({ state: 'hidden' });
  assert.deepEqual(writes, [{ body: revised }]);
}

let failed = 0;
for (const [width, height] of [[1440, 900], [390, 844]]) {
  for (const [name, check] of Object.entries({ 'apply-undo-save-calendar': mainFlow, ...checks })) {
    try {
      await withDesk(width, height, check);
      console.log(`PASS ${width}px ${name}`);
    } catch (error) {
      failed += 1;
      console.log(`FAIL ${width}px ${name}: ${error.message.split('\n').slice(0, 4).join(' | ')}`);
    }
  }
  try {
    await withDesk(width, height, standaloneFlow, { standalone: true });
    console.log(`PASS ${width}px standalone post agent proposal opens the composer`);
  } catch (error) {
    failed += 1;
    console.log(`FAIL ${width}px standalone post agent proposal: ${error.message.split('\n').slice(0, 4).join(' | ')}`);
  }
}
process.exit(failed ? 1 : 0);
