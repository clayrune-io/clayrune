// A live Desk with a fake server that has ONE agent route, the project's Desk
// conversation (mc/desk_agent_chat.py). Used by the smokes of the screens that
// have no chat of their own any more.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { installDemoFixtures, loadFixtures, workspaceFromFixtures } from './desk-v1-fixture-api.mjs';

export const root = fileURLToPath(new URL('../../', import.meta.url));
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
export const chatPath = '/api/desk/projects/clayrune/chat';
export const WIN = '.desk-v1-agent-window';

// `routes(request, path, json, srv)` answers what one smoke needs on top; it
// returns undefined for a path it does not know.
export async function boot(browser, { viewport = { width: 1440, height: 900 }, live = true, routes, setup } = {}) {
  const phone = viewport.width === 390;
  const context = await browser.newContext({ viewport, isMobile: phone, hasTouch: phone });
  const page = await context.newPage();
  const fx = loadFixtures();
  const workspace = workspaceFromFixtures(fx);
  const project = workspace.projects.find((row) => row.id === 'clayrune');
  project.presence = { ...project.presence, desk_agent: 'global:dave' };
  project.roster = [{ character: 'global:dave' }];
  const srv = { posts: [], desk: [], oldChat: [], errors: [], thread: [], reply: null, gate: null, later: [], n: 0, workspace, fx };
  setup?.(workspace, srv);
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
    if (path.startsWith('/api/desk/')) srv.desk.push({ method, path });
    // The old per-screen chats: nothing may call them now. An article's proposal
    // applier (.../chat/<turn id>) is not a chat; Accept and Undo still use it.
    if (/^\/api\/desk\/(campaigns|articles|studio\/articles|storyboard)\/([^/]+\/)?chat/.test(path)
        && !/^\/api\/desk\/studio\/articles\/[^/]+\/chat\/[^/]+$/.test(path)) {
      srv.oldChat.push(`${method} ${path}`);
      return json({ error: 'gone' }, 410);
    }
    if (path === `${chatPath}/read`) {
      srv.thread.push(...srv.later.splice(0));
      return json({ agent: { ref: 'global:dave', name: 'Dave' }, thread: srv.thread });
    }
    if (path === `${chatPath}/outcome`) return json({ outcome: reportOutcome(srv, request.postDataJSON()) });
    if (path === chatPath) {
      const body = request.postDataJSON();
      srv.posts.push(body);
      if (srv.gate) await srv.gate;
      const r = srv.reply(body);
      if (r.status) return json({ error: r.error }, r.status);
      const mk = (role, text, more) => ({ id: `tn-${++srv.n}`, role, text, agent: role === 'agent' ? 'Dave' : null, place: body.place, ...more });
      const turns = [mk('user', body.message), mk('agent', r.reply, r.turn)];
      srv.thread.push(...turns);
      return json({ agent: { ref: 'global:dave', name: 'Dave' }, turns, ...r.fields });
    }
    const own = routes?.(request, path, json, srv);
    if (own !== undefined) return own;
    if (path === '/api/desk/workspace') return json(workspace);
    if (path === '/api/desk/materials') return json({ library: { video: [], image: [] }, articles: [], online: { video: [], image: [] }, recent: [] });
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

export function reportOutcome(srv, { turn_id: id, status, note }) {
  const turn = srv.thread.find((row) => row.id === id);
  // mc/desk_agent_turn_outcome.py: a page's report moves a writer instruction only out of proposed or failed.
  const fixed = turn?.outcome?.kind === 'revise' && !['proposed', 'failed'].includes(turn.outcome.status);
  if (turn?.outcome && !fixed) turn.outcome = { ...turn.outcome, status, ...(note ? { note } : {}) };
  return turn?.outcome;
}

// A fresh page on the same fake server: only what was saved can still be on screen.
export async function reloadDesk(page) {
  await page.reload({ waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  await page.evaluate(() => window.sidebarNav('social'));
  await page.waitForSelector('.desk-v1-agent-bar');
  await page.waitForFunction(() => window.DeskV1Store.state().campaigns.length > 0);
  const project = page.locator('.desk-v1-agent-bar [data-bar-project]');
  if (await project.isVisible()) await project.selectOption('clayrune');
}

export function agentWindow(page, srv) {
  const win = page.locator(WIN);
  const field = win.locator('[data-chat-input]');
  const open = async () => {
    if (!await win.isVisible()) await page.locator('.desk-v1-agent-bar [data-bar-identity]').click();
    await win.waitFor();
  };
  // A send is over when its pending message has left the thread. The box's readOnly
  // only says so on a wide screen: a phone keeps it editable while sending (MC-1273).
  const settled = () => page.waitForFunction(() => !document.querySelector('.desk-v1-agent-window [data-chat-input]').readOnly
    && !document.querySelector('.desk-v1-agent-window [data-pending]'));
  return {
    win, field, open, settled,
    close: async () => { if (await win.isVisible()) await win.locator('[data-chat-close]').click(); },
    async send(message) {
      await open();
      const count = srv.posts.length;
      await field.fill(message);
      await field.press('Enter');
      await settled();
      assert.equal(srv.posts.length, count + 1, `"${message}" was sent once`);
      return srv.posts.at(-1);
    },
  };
}

// Every field a person can type to an agent in. After Unit 17 the Desk has one:
// the bar's line, or the open window's.
export const agentFields = (page) => page.$$eval(
  '[data-bar-message], .desk-v1-agent-window [data-chat-input], .desk-v1-posy-input, [data-sb-ask]',
  (els) => els.filter((el) => el.checkVisibility()).length);
