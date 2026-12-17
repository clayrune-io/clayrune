#!/usr/bin/env node
// Run with node tools/smoke/mobile-send-keeps-keyboard.mjs.
// The real dashboard runs against intercepted routes and a simulated IME.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { workspaceFromFixtures } from './desk-v1-fixture-api.mjs';

const root = new URL('../../', import.meta.url);
const html = readFileSync(new URL('static/index.html', root), 'utf8');
const files = loadStaticJsCss(fileURLToPath(root));
const workspace = workspaceFromFixtures();
const projects = workspace.projects.map(row => ({
  ...row, status: 'active', project_path: '/smoke/' + row.id, activity_log: [], backlog: [],
}));
const project = 'clayrune';
const session = 'smoke-mobile-chat';
const agent = { ref: 'global:claydo', name: 'Claydo' };
const guidePath = '/api/guide/stream';
const deskPath = '/api/desk/projects/clayrune/chat';
const agentPath = '/api/project/' + project + '/agent';
const height = 883, inset = 350;

const browser = await chromium.launch();
try {
  const page = await browser.newPage({ viewport: { width: 412, height }, isMobile: true, hasTouch: true });
  page.setDefaultTimeout(7000);
  const errors = [];
  const requests = [];
  const thread = [{ id: 'initial', role: 'agent', agent: agent.name, text: 'Ready for your message.', place: { surface: 'home' } }];
  page.on('pageerror', error => errors.push(error.message));
  await page.addInitScript(() => {
    const vv = new EventTarget();
    Object.assign(vv, { width: innerWidth, height: innerHeight, offsetTop: 0, scale: 1 });
    Object.defineProperty(window, 'visualViewport', { value: vv });
    // A later focus() can mask a transient blur in document.activeElement.
    window.composerBlurs = 0;
    document.addEventListener('focusout', event => {
      if (event.target.matches('.agent-task-input, .claydo-input, [data-bar-message], [data-chat-input]')) window.composerBlurs++;
    });
  });
  await page.route('**/*', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const json = body => route.fulfill({ json: body });
    if (request.url() === 'https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs') {
      return route.fulfill({ contentType: 'text/javascript', body: 'export default {initialize(){},async run(){}};' });
    }
    if (path === '/') return route.fulfill({ contentType: 'text/html', body: html });
    if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
    if (path === '/api/config') return json({ desk_v1_live: true });
    if (path === '/api/agent/providers') return json({ providers: [{ name: 'claude', installed: true }] });
    if (path === '/api/engine/preferences') return json({ providers: [] });
    if (path === '/api/characters') return json([{ scope: 'global', name: 'claydo', agent_name: 'Claydo' }]);
    if (path === '/api/projects') return json(projects);
    if (path === '/api/desk/workspace') return json(workspace);
    if (path === deskPath + '/read') return json({ agent, thread });
    if (path === agentPath + '/log' || path === '/api/project/' + project + '/conversations') return json([]);
    if (path === agentPath + '/status' || path === '/api/project/' + project + '/terminal/status') {
      return json({ sessions: [] });
    }
    if (request.method() === 'POST' && [guidePath, deskPath, agentPath + '/dispatch', agentPath + '/send'].includes(path)) {
      const body = request.postDataJSON();
      const refusal = await new Promise(resolve => requests.push({ path, body, resolve }));
      if (refusal) return json({ ok: false, error: refusal });
      if (path === guidePath) return route.fulfill({
        contentType: 'text/event-stream',
        body: 'data: ' + JSON.stringify({ type: 'done', answer: 'Guide reply' }) + '\n\n',
      });
      if (path === deskPath) {
        const turns = [
          { id: 'user-' + thread.length, role: 'user', text: body.message, place: body.place },
          { id: 'agent-' + thread.length, role: 'agent', agent: agent.name, text: 'Desk reply', place: body.place },
        ];
        thread.push(...turns);
        return json({ agent, turns });
      }
      return json({ ok: true, session_id: session });
    }
    if (path.startsWith('/api/desk/') && request.method() === 'GET') return json({ thread: [], library: [] });
    return route.abort();
  });

  const appHeight = () => page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--mc-app-vh')));
  const resizeKeyboard = pixels => page.evaluate(pixels => {
    visualViewport.height = innerHeight - pixels;
    visualViewport.dispatchEvent(new Event('resize'));
  }, pixels);
  const composer = (id) => page.locator(id);
  const assertOpen = async (input, label) => {
    assert.deepEqual(await input.evaluate(el => ({
      focused: document.activeElement === el, editable: !el.disabled && !el.readOnly, blurs: window.composerBlurs,
    })), { focused: true, editable: true, blurs: 0 }, label);
    assert.equal(await appHeight(), height - inset, label);
    const bounds = await input.boundingBox();
    assert.ok(bounds.y + bounds.height <= height - inset + 2, label);
  };
  const prepare = async (input, draft) => {
    await input.evaluate((el, value) => {
      el.focus();
      el.value = value;
      el.dispatchEvent(new Event('input', { bubbles: true }));
    }, draft);
    await resizeKeyboard(inset);
    await page.evaluate(() => { window.composerBlurs = 0; });
    await assertOpen(input, 'keyboard-open baseline');
  };
  const waitForSend = async (path, count, message) => {
    for (let i = 0; i < 100 && requests.length < count; i++) await page.waitForTimeout(20);
    assert.equal(requests.length, count, path);
    const pending = requests.at(-1);
    assert.equal(pending.path, path);
    assert.equal(pending.body.message ?? pending.body.question ?? pending.body.task, message);
    return pending.resolve;
  };

  await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  await page.evaluate(id => { openProjectModal(id); newAgentTab(id); }, project);
  await page.waitForFunction(id => window.characterCacheFor(id).length === 1 &&
    _agentProviders !== null && Array.isArray(agentLogCache[id]) && Array.isArray(conversationsCache[id]), project);

  const newChat = composer('#agent-task-' + project);
  const pendingChat = composer('[id^="agent-followup-_pending_"]');
  const chat = composer('#agent-followup-' + session);
  await prepare(newChat, 'First message');
  await page.locator('.composer-action[data-for="agent-task-clayrune"] .btn-send-arrow').tap();
  const acknowledge = await waitForSend(agentPath + '/dispatch', 1, 'First message');
  await assertOpen(pendingChat, 'New Chat while dispatch is pending');
  await pendingChat.fill('Follow-up draft');
  await pendingChat.evaluate(el => window.sendFollowup(el.dataset.project, el.id.slice('agent-followup-'.length)));
  acknowledge();
  await chat.waitFor();
  await assertOpen(chat, 'New Chat after session ID promotion');
  assert.equal(await chat.inputValue(), 'Follow-up draft');
  assert.equal(requests.length, 1);
  console.log('PASS 412px New Chat: focus, 533px layout and draft survive session creation');

  // Send after a typing pause, when the stale-inset status recovery used to
  // treat the still-focused keyboard as closed.
  await page.waitForTimeout(2100);
  await page.locator('.composer-action[data-for="agent-followup-smoke-mobile-chat"] .btn-send-arrow').tap();
  const sent = await waitForSend(agentPath + '/send', 2, 'Follow-up draft');
  await page.evaluate(sid => { window.sendFollowup('clayrune', sid); }, session);
  assert.equal(await chat.inputValue(), '');
  await assertOpen(chat, 'Follow-up while the server is pending');
  sent();
  await page.evaluate(sid => { updateAgentStatusUI(sid, 'idle'); refreshModal(); }, session);
  await assertOpen(chat, 'Follow-up after turn completion and modal refresh');
  assert.equal(requests.length, 2);
  await resizeKeyboard(0);
  assert.equal(await appHeight(), height);
  console.log('PASS 412px project follow-up: focus and 533px layout through Send and refresh, one POST, IME dismiss restores 883px');

  await page.evaluate(id => newAgentTab(id), project);
  await prepare(newChat, 'Refused first message');
  await page.locator('.composer-action[data-for="agent-task-clayrune"] .btn-send-arrow').tap();
  const refuse = await waitForSend(agentPath + '/dispatch', 3, 'Refused first message');
  await pendingChat.fill('Drafted while waiting');
  const alert = page.waitForEvent('dialog').then(dialog => dialog.dismiss());
  refuse('Could not start');
  await alert;
  await newChat.waitFor();
  assert.equal(await newChat.inputValue(), 'Refused first message\n\nDrafted while waiting');
  await resizeKeyboard(0);
  console.log('PASS 412px refused New Chat: the original message and next draft return together');

  await page.evaluate(id => { closeModalById(id); window.openClaydo(); }, project);
  const claydo = composer('#claydo-input');
  await prepare(claydo, 'Guide question');
  await page.locator('#claydo-send').tap();
  const guideReply = await waitForSend(guidePath, 4, 'Guide question');
  await assertOpen(claydo, 'Ask Claydo with reply pending');
  await claydo.fill('Next question');
  await claydo.press('Enter');
  guideReply();
  await page.getByText('Guide reply', { exact: true }).waitFor();
  await assertOpen(claydo, 'Ask Claydo after reply');
  assert.equal(await claydo.inputValue(), 'Next question');
  console.log('PASS 412px Ask Claydo: focus and 533px layout through Send and reply, one POST');

  await page.evaluate(() => closeModalById('__claydo'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  await page.evaluate(() => window.sidebarNav('social'));
  const bar = composer('[data-bar-message]');
  await page.locator('[data-bar-project]').selectOption(project);
  await page.getByText('Ready for your message.', { exact: true }).waitFor();
  await prepare(bar, 'Desk bar message');
  await page.locator('[data-bar-send]').tap();
  const barReply = await waitForSend(deskPath, 5, 'Desk bar message');
  await assertOpen(bar, 'Desk bar with reply pending');
  assert.equal(await bar.inputValue(), '');
  barReply();
  await page.locator('[data-bar-latest]').getByText('Desk reply', { exact: true }).waitFor();
  await assertOpen(bar, 'Desk bar after reply');
  console.log('PASS 412px Desk bar: focus and 533px layout through Send and reply');

  await resizeKeyboard(0);
  await page.locator('[data-bar-latest]').tap();
  const desk = composer('[data-chat-input]');
  await prepare(desk, 'Expanded Desk message');
  await page.locator('[data-chat-send]').tap();
  const deskReply = await waitForSend(deskPath, 6, 'Expanded Desk message');
  await assertOpen(desk, 'Expanded Desk chat with reply pending');
  await desk.press('Enter');
  deskReply();
  await page.waitForFunction(() => [...document.querySelectorAll('.desk-v1-agent-window-thread [data-role="agent"]')]
    .filter(el => el.textContent.includes('Desk reply')).length === 2);
  await assertOpen(desk, 'Expanded Desk chat after reply');
  await desk.fill('Desk Enter message');
  await desk.press('Enter');
  const enterReply = await waitForSend(deskPath, 7, 'Desk Enter message');
  await assertOpen(desk, 'Expanded Desk chat after Enter');
  enterReply();
  assert.equal(requests.length, 7);
  assert.deepEqual(errors, []);
  console.log('PASS 412px expanded Desk: focus and 533px layout through Send, reply and Enter, one POST per message');
} finally {
  await browser.close();
}
