// Not a smoke: a live-mode Desk calendar with an in-memory server, shared by
// desk-v1-video-post.mjs and desk-v1-post-delete-scope.mjs. The server half
// mirrors what desk_pieces does to a version: a new text or a state change
// drops the approval, and nothing here can grant one.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { workspaceFromFixtures } from './desk-v1-fixture-api.mjs';

export const root = fileURLToPath(new URL('../../', import.meta.url));
const html = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const APPROVED = ['approved', 'scheduled'];

export const at = (day) => `2026-12-${day}T10:00:00-08:00`;
export const version = (id, channelId, state, day, body = 'Draft copy') => ({
  id, channelId, state, revision: 0, body, ...(day ? { publishAt: at(day) } : {}),
  ...(APPROVED.includes(state) ? { approved: { by: 'you' } } : {}),
});

export async function desk(browser, { width, tone, pieces }) {
  const phone = width === 390;
  const page = await browser.newPage({ viewport: { width, height: phone ? 844 : 900 }, hasTouch: phone, isMobile: phone });
  page.setDefaultTimeout(6000);
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.clock.setFixedTime(new Date('2026-12-07T09:00:00-08:00'));
  await page.addInitScript((value) => localStorage.setItem('mc_tone', value), tone);
  const workspace = workspaceFromFixtures();
  for (const project of workspace.projects) project.presence = { ...project.presence, desk_agent: 'global:dave' };
  const camp = workspace.campaigns.find((campaign) => campaign.id === 'camp-1');
  camp.plan.accounts = ['ch-x-ron', 'ch-li-page', 'ch-blog'];
  workspace.campaigns = [camp];
  workspace.pieces = pieces.map(({ id, versions, ...extra }) => ({
    id, title: id, kind: 'post', body: '', assets: [], campaignId: camp.id, projectId: camp.projectId,
    versions: structuredClone(versions), ...extra,
  }));
  const writes = [];
  const trashed = new Map();
  const refused = new Set(); // version ids the server will not archive
  await page.route('**/*', async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const json = (body, status = 200) => route.fulfill({ status, json: body });
    if (path === '/') return route.fulfill({ contentType: 'text/html', body: html });
    if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
    if (path === '/api/config') return json({ desk_v1_live: true, user_timezone: 'America/Los_Angeles' });
    if (path === '/api/projects') return json(workspace.projects.map((project) => ({ ...project, status: 'active', activity_log: [], backlog: [] })));
    if (path === '/api/characters') return json([{ scope: 'global', name: 'dave', agent_name: 'Dave', avatar: 'fig:guard' }]);
    if (path === '/api/local-auth/status') return json({ configured: true });
    if (path === '/api/desk/workspace') return json(workspace);
    if (path.startsWith('/api/desk/projects/') && path.endsWith('/chat')) return json({ agent: { ref: 'global:dave', name: 'Dave' }, thread: [] });
    if (path.endsWith('/storyboard')) return json({ rev: 0, story: '', scenes: [], pending_edits: [] });
    if (path === '/api/desk/pieces' && req.method() === 'GET') return json(workspace.pieces);
    if (req.method() !== 'GET' && path.startsWith('/api/desk/')) {
      const body = req.postDataJSON() || {};
      writes.push({ method: req.method(), path, body });
      const restore = path.match(/^\/api\/desk\/studio\/trash\/([^/]+)\/restore$/);
      if (restore) {
        const piece = trashed.get(restore[1]);
        for (const row of piece.versions) if (APPROVED.includes(row.state)) Object.assign(row, { state: 'needs_review', approved: null });
        workspace.pieces.push(piece);
        return json(piece);
      }
      const match = path.match(/^\/api\/desk\/pieces\/([^/]+)(?:\/(trash|versions(?:\/[^/]+)?))?$/);
      const piece = match && workspace.pieces.find((item) => item.id === match[1]);
      if (!piece) return json({ error: 'not stubbed' }, 404);
      if (match[2] === 'trash') {
        trashed.set(piece.id, piece);
        workspace.pieces.splice(workspace.pieces.indexOf(piece), 1);
        return json({ token: piece.id });
      }
      if (match[2]?.startsWith('versions/')) {
        const row = piece.versions.find((item) => item.id === match[2].split('/')[1]);
        if (refused.has(row.id) && body.state === 'archived') return json({ error: 'refused' }, 409);
        const changed = (body.state && body.state !== row.state) || ('body' in body && body.body !== row.body);
        Object.assign(row, body);
        if (changed && APPROVED.includes(row.state)) row.state = 'needs_review';
        if (changed) row.approved = null;
      } else if (!match[2]) Object.assign(piece, body);
      return json(piece);
    }
    if (path === '/assets/claydo-idle.webp') return route.fulfill({ contentType: 'image/webp', body: readFileSync(resolve(root, 'assets/claydo-idle.webp')) });
    if (path === '/api/avatars/guard') return route.fulfill({ contentType: 'image/webp', body: readFileSync(resolve(root, 'assets/avatars/guard.webp')) });
    if (path.startsWith('/api/desk/')) return json({ thread: [], library: [] });
    return route.abort();
  });
  await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  await page.evaluate(() => window.sidebarNav('social'));
  const calendar = page.locator('.desk-v1-calendar-home');
  await calendar.waitFor();
  if (!phone) await page.locator('[data-modal-id="__desk"] .modal-maximize').click();
  const press = (control) => (phone ? control.tap() : control.click());
  // The dated card a post has on one day of the week view.
  const dayCard = (id, day) => calendar.locator(`[data-home-day="2026-12-${day}"] [data-home-post="${id}"]`);
  const piece = (id) => workspace.pieces.find((item) => item.id === id);
  const row = (id, versionId) => piece(id).versions.find((item) => item.id === versionId);
  const until = async (check, message) => {
    for (let i = 0; i < 120; i += 1) {
      if (await check()) return;
      await page.waitForTimeout(50);
    }
    assert.fail(message);
  };
  return { page, phone, calendar, press, dayCard, piece, row, writes, errors, until, workspace, refused };
}
