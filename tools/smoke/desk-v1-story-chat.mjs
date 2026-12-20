#!/usr/bin/env node
/**
 * Desk Studio storyboard and the one Desk conversation (Ron 2026-12-08: "single agent
 * that walks with the user everywhere"). The storyboard has no chat of its own; the
 * Desk agent window is where a person asks, and a scene change is applied to the page.
 * A fake server stands in for /api/desk/* (the server half is pinned by
 * tests/test_desk_agent_place_story.py); what is under test is what the browser sends
 * and what it applies. Step 8 alone sends the chat to the real routes
 * (_desk_agent_handoff_server.py; set MC_PYTHON if `python` lacks Flask).
 *
 *   1. No panel   -> no thread or message box beside the storyboard; the Model row stays.
 *   2. Question   -> POSTs {place: storyboard + board + scene, context}; changes nothing.
 *   3. About      -> a selected scene shows as "About: scene 2"; its X clears the selection.
 *   4. Scene      -> a change is applied once, saved, noted under the reply; Undo restores it.
 *   4b. Picture   -> an agent-set library picture shows on the scene and is saved; Undo removes it.
 *   5. Board      -> with no scene selected a whole-board change is applied; Undo restores it.
 *   6. Moved      -> a change for a scene removed while the agent worked is not applied, and says so.
 *   7. Failed     -> the text is back in the box and nothing changed.
 *   8. Handoff    -> a storyboard with no campaign hands work on for real; the card shows
 *                    and the child's result arrives by itself.
 *   9. Sample     -> the demo storyboard works with no agent and no chat of its own.
 *  10. Shots      -> 1440 and 390 with the window open, into SMOKE_SCREENSHOT_DIR or docs/desk_v1/screens/.
 *
 * RUN   cd tools/smoke && node desk-v1-story-chat.mjs
 */
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { reloadDesk, reportOutcome } from './_desk-one-agent.mjs';
import { screensDir } from './_screens.mjs';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { installDemoFixtures, loadFixtures, workspaceFromFixtures } from './desk-v1-fixture-api.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const SHOTS = screensDir(root, 'docs/desk_v1/screens',
  process.env.SMOKE_SCREENSHOT_DIR && resolve(root, process.env.SMOKE_SCREENSHOT_DIR));
const chatPath = '/api/desk/projects/clayrune/chat';
const MADE = [
  { label: 'Cold open', line: 'Black screen, a single cursor blinks.', duration_sec: 4 },
  { label: 'The click', line: 'Close on the installer button, one click.', duration_sec: 3 },
  { label: 'Done', line: 'The dashboard appears fully loaded.', duration_sec: 5 },
];
const STORY = 'Shot 1: a cursor blinks. Shot 2: the button is clicked. Shot 3: the dashboard appears.';
const SCENE = '.desk-v1-sb-scene';
const WIN = '.desk-v1-agent-window';

async function boot(browser, viewport, live = true) {
  const context = await browser.newContext({ viewport, isMobile: viewport.width === 390, hasTouch: viewport.width === 390 });
  const page = await context.newPage();
  const fx = loadFixtures();
  const workspace = workspaceFromFixtures(fx);
  const project = workspace.projects.find((row) => row.id === 'clayrune');
  project.presence = { ...project.presence, desk_agent: 'global:dave' };
  project.roster = [{ character: 'global:dave' }];
  const srv = { posts: [], puts: [], oldChat: [], errors: [], boards: {}, thread: [], reply: null, gate: null, later: [], n: 0 };
  page.on('pageerror', (error) => srv.errors.push(error.message));
  if (!live) await installDemoFixtures(page);
  await page.route('**/*', async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const method = request.method();
    const json = (body, status = 200) => route.fulfill({ json: body, status });
    if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
    if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
    if (path === '/api/config') return json({ desk_v1: true, desk_v1_live: live });
    if (path === '/api/characters') return json([{ scope: 'global', name: 'dave', agent_name: 'Dave' }]);
    if (path === '/api/local-auth/status') return json({ configured: true });
    if (path === '/api/projects') return json(workspace.projects.map((row) => ({ ...row, status: 'active', activity_log: [], backlog: [] })));
    if (path === '/api/desk/workspace') return json(workspace);
    if (path === '/api/desk/materials') return json({ library: { video: [], image: [] }, articles: [], online: { video: [], image: [] }, recent: [] });
    if (path === '/api/desk/studio/storyboards') return json({ storyboards: [] });
    if (path.startsWith('/api/desk/storyboard/chat')) { srv.oldChat.push(path); return json({ error: 'gone' }, 410); }
    if (srv.real && (path === chatPath || path === `${chatPath}/read`)) {
      if (path === chatPath) srv.posts.push(request.postDataJSON());
      return route.fulfill({ response: await route.fetch({ url: srv.real + path }) });
    }
    if (path === `${chatPath}/read`) {
      const extra = srv.later.splice(0);
      srv.thread.push(...extra);
      return json({ agent: { ref: 'global:dave', name: 'Dave' }, thread: srv.thread });
    }
    if (path === `${chatPath}/outcome`) return json({ outcome: reportOutcome(srv, request.postDataJSON()) });
    if (path === chatPath) {
      const body = request.postDataJSON();
      srv.posts.push(body);
      if (srv.gate) await srv.gate;
      const r = srv.reply(body);
      if (r.status) return json({ error: r.error }, r.status);
      // What the server saves beside a proposed change, or beside one it refused.
      const outcome = r.change ? { kind: 'change', status: 'proposed', summary: r.change.summary }
        : r.rejected ? { kind: 'change', status: 'failed', note: r.rejected } : null;
      const mk = (role, text, more) => ({ id: `tn-${++srv.n}`, role, text, agent: role === 'agent' ? 'Dave' : null, place: body.place, ...more });
      const turns = [mk('user', body.message), mk('agent', r.reply, outcome && { outcome })];
      srv.thread.push(...turns);
      return json({ agent: { ref: 'global:dave', name: 'Dave' }, turns, ...(r.change ? { change: r.change } : {}), ...(outcome ? { outcome } : {}) });
    }
    if (path === '/api/desk/storyboard/generate') {
      return json({ agent: null, provider: 'claude', model: 'sonnet', mode: 'board',
        scenes: MADE.map((s) => ({ ...s, id: `g${++srv.n}`, picture: null, edited: false })) });
    }
    const board = path.match(/^\/api\/desk\/(pieces|studio)\/([^/]+)\/storyboard$/);
    if (board) {
      const key = `${board[1]}:${board[2]}`;
      const now = srv.boards[key] || { rev: 0, scenes: [], pending_edits: [], title: '', story: '' };
      if (method === 'GET') return json(now);
      const body = request.postDataJSON();
      srv.puts.push(body);
      srv.boards[key] = { rev: now.rev + 1, title: body.title || now.title, story: typeof body.story === 'string' ? body.story : now.story,
        scenes: body.scenes, pending_edits: body.pending_edits || [] };
      return json(srv.boards[key]);
    }
    if (path.startsWith('/api/desk/') && method === 'GET') return json({ thread: [], library: [] });
    return route.abort();
  });
  await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  await page.evaluate(() => window.sidebarNav('social'));
  await page.waitForSelector('.desk-v1-agent-bar');
  await page.waitForFunction(() => window.DeskV1Store.state().campaigns.length > 0);
  return { context, page, srv };
}

const register = (pid, name, command) => fetch('http://localhost:5199/api/processes/register', {
  method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ pid, name, command, project_id: 'mission_control' }),
}).catch(() => {}); // no Clayrune server on this machine: nothing to register with

async function handoffServer() {
  const script = resolve(root, 'tools/smoke/_desk_agent_handoff_server.py');
  const child = spawn(process.env.MC_PYTHON || 'python', [script], { cwd: root, stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  child.stderr.on('data', (data) => { stderr += data; });
  await register(child.pid, 'Storyboard hand-off smoke server', 'python tools/smoke/_desk_agent_handoff_server.py');
  const port = await new Promise((done, fail) => {
    child.stdout.once('data', (data) => done(JSON.parse(String(data).split('\n')[0]).port));
    child.once('exit', (code) => fail(new Error(`hand-off server exited ${code}: ${stderr}`)));
  });
  const origin = `http://127.0.0.1:${port}`;
  return { origin, stop: () => fetch(`${origin}/__shutdown`, { method: 'POST' }).catch(() => child.kill()) };
}

const labels = (page) => page.$$eval(`[data-storyboard] ${SCENE}`, (els) => els.map((e) => e.dataset.sceneLabel));
const select = (page, label) => page.locator(`${SCENE}[data-scene-label="${label}"] [data-scene-title]`).click();

async function newVideo(page) {
  await page.evaluate(() => window.deskV1Nav('studio-create', { kind: 'video' }));
  await page.waitForSelector('[data-storyboard]');
  await page.waitForSelector('[data-sb-story]:not([disabled])');
}

const handedChildren = []; // the children each viewport's own step 8 launched

async function run(browser, viewport, real) {
  const phone = viewport.width === 390;
  const { context, page, srv } = await boot(browser, viewport);
  try {
    await newVideo(page);
    const win = page.locator(WIN);
    const field = win.locator('[data-chat-input]');
    const about = win.locator('[data-chat-about]');
    const lastNote = win.locator('[data-place-note]').last();
    const openWindow = async () => {
      if (!await win.isVisible()) await page.locator('.desk-v1-agent-bar [data-bar-identity]').click();
      await win.waitFor();
    };
    const closeWindow = async () => { if (await win.isVisible()) await win.locator('[data-chat-close]').click(); };
    const send = async (message) => {
      await openWindow();
      const count = srv.posts.length;
      await field.fill(message);
      await field.press('Enter');
      await page.waitForFunction(() => !document.querySelector('.desk-v1-agent-window [data-chat-input]').readOnly);
      assert.equal(srv.posts.length, count + 1, `"${message}" was sent once`);
      return srv.posts.at(-1);
    };
    const undo = async () => {
      await closeWindow();
      await page.locator('#desk-v1-undo').click();
    };

    // The storyboard, with three scenes made from the story.
    await page.fill('[data-sb-story]', STORY);
    await page.waitForTimeout(900);
    await page.locator('[data-story-make]').click();
    await page.waitForFunction(() => document.querySelectorAll('[data-storyboard] .desk-v1-sb-scene').length === 3);
    await page.waitForTimeout(600);
    await page.locator('.desk-v1-agent-bar [data-bar-project]').selectOption('clayrune');

    // 1. No chat of its own.
    assert.equal(await page.locator('[data-sb-agent] textarea, [data-sb-agent] [data-chat-thread], [data-sb-ask]').count(), 0);
    assert.equal(await page.locator('[data-sb-agent] [data-sb-agent-head]').count(), 1);
    assert.equal(await page.locator('[data-sb-agent] [data-studio-model-host]').count() > 0, true, 'the Model row stays');

    // 2. A question changes nothing.
    srv.reply = () => ({ reply: 'One click with no prompt is the whole promise.' });
    await select(page, 'The click');
    srv.puts.length = 0;
    await openWindow();
    assert.equal(await about.locator('[data-chat-topic]').textContent(), 'About: scene 2');
    const asked = await send('why does scene 2 work?');
    assert.equal(asked.place.surface, 'storyboard');
    assert.equal(asked.place.board.kind, 'studio');
    assert.equal(asked.place.scene, 2);
    assert.equal(asked.context.story, STORY);
    assert.deepEqual(asked.context.scenes.map((s) => s.label), MADE.map((s) => s.label));
    assert.deepEqual(await labels(page), MADE.map((s) => s.label));
    assert.equal(srv.puts.length, 0, 'a question saves nothing');
    assert.equal(await win.locator('[data-place-note]').count(), 0);

    // 3. Clearing "About" clears the selection.
    await win.locator('[data-chat-clear]').click();
    await about.waitFor({ state: 'hidden' });
    assert.equal(await page.locator(`${SCENE}.desk-v1-sb-selected`).count(), 0);

    // 4. One scene changes once, and Undo takes it back.
    await closeWindow();
    await select(page, 'The click');
    srv.reply = () => ({
      reply: 'Slower it is.',
      change: { mode: 'scene', scene_number: 2, scene: { label: 'The click, slower', line: 'Slow push-in, then the click.', duration_sec: 6 }, summary: 'Changed scene 2.', numbers: { changed: [2], added: [], removed: [] } },
    });
    srv.puts.length = 0;
    await send('make it slower');
    await page.waitForSelector(`${SCENE}[data-scene-label="The click, slower"]`);
    await lastNote.filter({ hasText: 'Changed scene 2. Undo takes it back.' }).waitFor();
    await page.waitForTimeout(600);
    assert.equal(srv.puts.length, 1, 'the change is saved once');
    assert.deepEqual(await labels(page), ['Cold open', 'The click, slower', 'Done']);
    mkdirSync(SHOTS, { recursive: true });
    await page.screenshot({ path: resolve(SHOTS, `story-one-agent-${viewport.width}.png`), animations: 'disabled' });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth), 'no sideways scroll');
    await undo();
    await page.waitForSelector(`${SCENE}[data-scene-label="The click"]`);
    assert.deepEqual(await labels(page), MADE.map((s) => s.label));

    // 4b. The agent sets a scene's picture from the library; Undo takes it off again.
    const PIC = { path: 'desk/library/image/storyboard/click.png', kind: 'image', title: 'click.png', src: '/api/desk/library/file/click.png' };
    await closeWindow();
    // Step 4 left scene 2 selected; a second click would clear it.
    if (!await page.locator(`${SCENE}.desk-v1-sb-selected[data-scene-label="The click"]`).count()) await select(page, 'The click');
    srv.reply = () => ({
      reply: 'Put the click shot on it.',
      change: { mode: 'scene', scene_number: 2, scene: { ...MADE[1], picture: PIC }, summary: 'Changed scene 2: set its picture.', numbers: { changed: [2], added: [], removed: [] } },
    });
    srv.puts.length = 0;
    assert.equal((await send('use the click picture on scene 2')).place.scene, 2);
    const pictured = page.locator(`${SCENE}[data-scene-label="The click"] img[src="${PIC.src}"]`);
    await pictured.waitFor({ state: 'attached' });
    await page.waitForTimeout(600);
    assert.equal(srv.puts.length, 1, 'the picture change is saved once');
    assert.equal(srv.puts[0].scenes[1].picture?.path, PIC.path, 'the saved scene carries the picture');
    await undo();
    await pictured.waitFor({ state: 'detached' });
    assert.equal(await page.locator(`${SCENE}[data-scene-label="The click"] img`).count(), 0, 'Undo removes the picture');

    // 5. A whole-board change, with nothing selected.
    await page.evaluate(() => window.DeskV1Studio.board().bridge.deselect());
    srv.reply = () => ({
      reply: 'Dropped the opener.',
      change: { mode: 'board', summary: 'Removed scene 1.', numbers: { removed: [1] },
        scenes: [{ from: 2, ...MADE[1] }, { from: 3, ...MADE[2] }] },
    });
    const whole = await send('drop the opener');
    assert.equal(whole.place.scene, null);
    await page.waitForFunction(() => document.querySelectorAll('[data-storyboard] .desk-v1-sb-scene').length === 2);
    await lastNote.filter({ hasText: 'Removed scene 1.' }).waitFor();
    await undo();
    await page.waitForFunction(() => document.querySelectorAll('[data-storyboard] .desk-v1-sb-scene').length === 3);
    assert.deepEqual(await labels(page), MADE.map((s) => s.label));

    // 6. The board moved while the agent worked.
    let answer;
    srv.gate = new Promise((done) => { answer = done; });
    srv.reply = () => ({ reply: 'Removed the end.', change: { mode: 'board', summary: 'Removed scene 3.', scenes: [{ from: 1, ...MADE[0] }, { from: 2, ...MADE[1] }] } });
    await openWindow();
    await field.fill('drop the end');
    await field.press('Enter');
    // The box takes no edits while the agent works: read-only on a desktop, and on a
    // phone each edit is refused so the keyboard stays open (desk-v1-agent-field.js).
    await page.waitForFunction((phone) => {
      const box = document.querySelector('.desk-v1-agent-window [data-chat-input]');
      return phone ? !box.dispatchEvent(new InputEvent('beforeinput', { bubbles: true, cancelable: true, inputType: 'insertText', data: 'x' })) : box.readOnly;
    }, phone);
    await page.evaluate(() => { const scenes = window.DeskV1Studio.board().bridge.ctx().detail.scenes; scenes.splice(0, 1); });
    answer();
    srv.gate = null;
    await lastNote.filter({ hasText: 'Not applied, nothing on the storyboard changed: the storyboard changed while the agent was working.' }).waitFor();
    assert.equal(await page.evaluate(() => window.DeskV1Studio.board().bridge.ctx().detail.scenes.length), 2);

    // 7. A failed send gives the text back.
    srv.reply = () => ({ status: 502, error: 'The engine is unavailable.' });
    srv.puts.length = 0;
    await send('keep this text');
    await win.locator('[data-chat-status]').filter({ hasText: 'The engine is unavailable.' }).waitFor();
    assert.equal(await field.inputValue(), 'keep this text');
    assert.equal(srv.puts.length, 0);

    // 7b. Retry keeps the scene it was first sent about, whatever is selected now. A
    // saved message with the same words about another scene does not swallow it.
    await field.fill('');
    await closeWindow();
    await page.evaluate(() => window.DeskV1Studio.board().bridge.repaint());
    await select(page, 'The click');
    srv.reply = () => ({ status: 502, error: 'The engine is unavailable.' });
    const first = await send('shorten this');
    assert.equal(first.place.scene, 1);
    await closeWindow();
    await select(page, 'Done');
    srv.thread.push({ id: 'elsewhere-1', role: 'user', text: 'shorten this', place: { ...first.place, scene: 2 } });
    srv.reply = () => ({
      reply: 'Shorter.',
      change: { mode: 'scene', scene_number: 1, scene: { label: 'The click, short', line: 'Click.', duration_sec: 1 }, summary: 'Changed scene 1.' },
    });
    await openWindow();
    const sentBefore = srv.posts.length;
    await win.locator('[data-chat-send]', { hasText: 'Retry' }).click();
    await page.waitForSelector(`${SCENE}[data-scene-label="The click, short"]`);
    assert.equal(srv.posts.length, sentBefore + 1, 'the retry was sent');
    assert.equal(srv.posts.at(-1).place.scene, 1);
    assert.deepEqual(srv.posts.at(-1).context.scenes, first.context.scenes);
    assert.deepEqual(await labels(page), ['The click, short', 'Done']);

    // 8. Work handed to another agent, by the real routes: this storyboard has no campaign.
    srv.real = real;
    const launchedNow = async () => (await (await fetch(`${real}/__launched`)).json()).launched;
    const already = await launchedNow();
    const handed = await send('build me a page for it');
    assert.equal(handed.place.surface, 'storyboard');
    assert.equal(handed.place.campaign_id, null);
    // This turn's own launch: one more child than before, and not one an earlier viewport made.
    const child = `child-${already.length + 1}`;
    await win.locator(`[data-dispatch-card="${child}"]`).waitFor({ timeout: 9000 });
    const after = await launchedNow();
    assert.equal(after.length, already.length + 1, 'this turn launched exactly one more child');
    assert.ok(!handedChildren.includes(child), `${child} was already made by an earlier viewport`);
    handedChildren.push(child);
    await fetch(`${real}/__finish`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ child }) });
    // This turn's own child reported back: the result is inside that child's card, not an earlier child's.
    await win.locator(`[data-dispatch-card="${child}"]`, { hasText: 'The page is built.' }).waitFor({ timeout: 9000 });
    srv.real = null;

    // 9. A change the server refused says so beside the reply; a reload still says
    // what became of each change.
    const refused = 'Not applied, nothing on the storyboard changed: there is no scene 9.';
    srv.reply = () => ({ reply: 'Dropped scene 9.', rejected: 'there is no scene 9' });
    await send('drop scene 9');
    await lastNote.filter({ hasText: refused }).waitFor();
    // The refusal is read BEFORE the reply, whose prose may say the change was made.
    assert.equal(await win.locator('[data-role="agent"]').last().evaluate((m) => {
      const lead = m.querySelector('[data-place-note-lead]');
      const prose = m.querySelector('.desk-v1-agent-window-md');
      return !!lead && (!prose || !!(lead.compareDocumentPosition(prose) & Node.DOCUMENT_POSITION_FOLLOWING));
    }), true, 'the refused note leads the reply');
    await reloadDesk(page);
    await openWindow();
    const saved = win.locator('[data-place-note]');
    await saved.filter({ hasText: 'Applied: Changed scene 2.' }).waitFor();
    await saved.filter({ hasText: 'Not applied, nothing on the storyboard changed: the storyboard changed while the agent was working.' }).waitFor();
    await saved.filter({ hasText: refused }).waitFor();

    assert.deepEqual(srv.oldChat, [], 'the old storyboard thread is not read');
    assert.deepEqual(srv.errors, []);
    console.log(`  ok ${viewport.width}${phone ? ' (phone)' : ''}: storyboard asks and changes through the one Desk conversation`);
  } finally {
    await context.close();
  }
}

async function sample(browser) {
  const { context, page, srv } = await boot(browser, { width: 1440, height: 950 }, false);
  try {
    await page.evaluate(() => window.deskV1Nav('storyboard', { campaignId: 'camp-1', familyId: 'fam-install-video' }));
    await page.waitForSelector('[data-storyboard] .desk-v1-sb-scene');
    assert.equal(await page.locator('[data-sb-agent] textarea, [data-sb-ask]').count(), 0);
    assert.equal(await page.evaluate(() => window.DeskV1Studio.board()), null, 'the sample board is no place of the conversation');
    assert.equal(srv.posts.length, 0);
    assert.deepEqual(srv.errors, []);
    console.log('  ok sample storyboard renders with no agent and no chat of its own');
  } finally {
    await context.close();
  }
}

const handoff = await handoffServer();
let browser;
try {
  browser = await chromium.launch();
  await run(browser, { width: 1440, height: 950 }, handoff.origin);
  await run(browser, { width: 390, height: 844 }, handoff.origin);
  await sample(browser);
  console.log('PASS: desk-v1-story-chat');
} finally {
  await browser?.close();
  await handoff.stop();
}
