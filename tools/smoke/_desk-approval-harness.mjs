// The fake Desk server and page the approval smokes drive. Live mode; nothing here
// reaches a real workspace. The page opens on the To review queue.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { workspaceFromFixtures } from './desk-v1-fixture-api.mjs';

export const LONG = ['Line one of a long post.', 'Line two.', 'Line three.', 'Line four.', 'Line five.',
  'The sixth line is the one a clamped card hides.'].join('\n');

const root = fileURLToPath(new URL('../../', import.meta.url));
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const png = readFileSync(new URL('./fixtures/tiny-thumb.png', import.meta.url));
const webm = readFileSync(new URL('./fixtures/tiny-poster.webm', import.meta.url));
const mp4 = readFileSync(new URL('./fixtures/local-video.mp4', import.meta.url));
export const PASS = 'fixture-passcode';

const picture = (id, name) => ({ id, kind: 'image', title: name, src: `/api/serve-image?path=${name}` });
const video = (id, name) => ({ id, kind: 'video', title: name, play: `/api/serve-file?inline=1&path=${name}` });

function server() {
  const workspace = workspaceFromFixtures();
  const campaign = workspace.campaigns.find((row) => row.id === 'camp-1');
  campaign.plan.title = 'In their own words';
  campaign.plan.end = { date: '2026-12-31' };
  campaign.approval = null;
  workspace.campaigns = [campaign];
  for (const account of workspace.accounts) {
    Object.assign(account, { capability: 'api', health: 'ok', publish: { ready: true, reason: null, unattended_ok: true } });
  }
  const texts = new Map();                              // digest -> the text it covers
  const stamp = (piece) => {
    const version = piece.versions[0];
    version.mediaKey = piece.assets.map((asset) => `${asset.id}.${asset.sha || 0}`).join('+') || 'none';
    version.signInKey = 'fixture-sign-in';
    version.approvalDigest = `d:${version.body || piece.body}|${version.mediaKey}`;
    texts.set(version.approvalDigest, version.body || piece.body);
  };
  const piece = (id, body, day, assets) => {
    const out = { id, campaignId: campaign.id, projectId: campaign.projectId, kind: 'post', title: `Title ${id}`, body, assets,
      versions: [{ id: `${id}-v`, channelId: 'ch-x-ron', state: 'needs_review', body: '', xPostPrice: 0.015,
        claims: [], claimsState: {}, publishAt: `2026-12-${day}T10:00:00-08:00`, approved: null }] };
    stamp(out);
    return out;
  };
  workspace.pieces = [
    piece('one', 'First line, which stays.\nSecond line as it was read.', '09', [picture('a1', 'chart.png')]),
    piece('long', LONG, '10', []),
    piece('film', 'A post with a film.', '11', [video('v1', 'clip.webm')]),
  ];
  const find = (id) => workspace.pieces.find((row) => row.id === id);
  const rewrite = (id, body) => { const row = find(id); row.body = body; stamp(row); };
  return { workspace, find, rewrite, stamp, texts, approved: [], released: [], broken: new Set(), loads: [] };
}

// `setup` changes the fake workspace before the page first reads it.
export async function desk(viewport, theme, work, setup) {
  const phone = viewport.width < 700;
  const context = await chromium.launchPersistentContext('', {
    viewport, timezoneId: 'America/Los_Angeles', isMobile: phone, hasTouch: phone,
  });
  try {
    const page = context.pages()[0];
    page.setDefaultTimeout(6000);
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.clock.setFixedTime(new Date('2026-12-07T09:00:00-08:00'));
    await page.addInitScript((tone) => localStorage.setItem('mc_tone', tone), theme);
    const fake = server();
    setup?.(fake);
    const { workspace, find } = fake;
    const answer = (pieceId, digest, now = false) => {
      const version = find(pieceId).versions[0];
      if (digest !== version.approvalDigest) return false;
      Object.assign(version, { state: now ? 'submitted' : 'scheduled', approved: { by: 'human' } });
      fake.approved.push([version.id, digest]);
      return true;
    };
    await page.route('**/*', (route) => {
      const req = route.request(), url = new URL(req.url()), path = url.pathname, method = req.method();
      const json = (body, status = 200) => route.fulfill({ status, json: body });
      // Opening a project window imports the diagram library from a CDN.
      if (url.host === 'cdn.jsdelivr.net' && path.endsWith('.mjs')) {
        return route.fulfill({ contentType: 'text/javascript', headers: { 'access-control-allow-origin': '*' },
          body: 'export default { initialize() {}, run() {}, render: async () => ({ svg: "" }) };' });
      }
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      if (path === '/api/serve-image' || path === '/api/serve-file') {
        const name = url.searchParams.get('path');
        fake.loads.push(`${name}?${url.searchParams.get('k') || ''}`);
        if (fake.broken.has(name)) return route.fulfill({ status: 404, body: '' });
        if (name === 'local-video.mp4') return route.fulfill({ contentType: 'video/mp4', body: mp4 });
        return route.fulfill(path === '/api/serve-image' ? { contentType: 'image/png', body: png } : { contentType: 'video/webm', body: webm });
      }
      if (path === '/api/config') return json({ desk_v1_live: true, user_timezone: 'America/Los_Angeles' });
      if (path === '/api/projects') return json(workspace.projects.map((row) => ({ status: 'active', activity_log: [], backlog: [], ...row })));
      if (path === '/api/characters') return json([]);
      if (path === '/api/local-auth/status') return json({ configured: true });
      if (path === '/api/desk/workspace') return json(workspace);
      if (path === '/api/desk/pieces' && method === 'GET') return json(workspace.pieces);
      const save = path.match(/^\/api\/desk\/pieces\/([^/]+)\/versions\/[^/]+$/);
      if (save && method === 'PATCH') {
        const row = find(save[1]);
        Object.assign(row.versions[0], req.postDataJSON());
        fake.stamp(row);
        return json(row);
      }
      const queue = path.match(/^\/api\/project\/([^/]+)\/social\/queue$/);
      if (queue && method === 'GET') return json(workspace.projects.find((row) => row.id === queue[1])?.social_queue || []);
      const attach = path.match(/^\/api\/desk\/pieces\/([^/]+)\/assets$/);
      if (attach && method === 'POST') {
        const row = find(attach[1]);
        row.assets.push(picture(req.postDataJSON().id, req.postDataJSON().title));
        fake.stamp(row);
        return json(row);
      }
      const approve = path.match(/^\/api\/desk\/pieces\/([^/]+)\/versions\/[^/]+\/approve$/);
      if (approve && method === 'POST') {
        const body = req.postDataJSON();
        return answer(approve[1], body.digest, body.scheduled_at === null) ? json(find(approve[1]))
          : json({ error: 'this post changed since you looked: review it again', code: 'changed_since_shown' }, 409);
      }
      if (path === '/api/desk/review/approve-all' && method === 'POST') {
        return json({ results: req.postDataJSON().items.map((item) => ({ piece_id: item.piece_id, version_id: item.version_id,
          ...(answer(item.piece_id, item.digest) ? { result: 'approved' }
            : { result: 'skipped', reason: 'this post changed since you looked', code: 'changed_since_shown' }) })) });
      }
      const release = path.match(/^\/api\/project\/[^/]+\/social\/queue\/([^/]+)\/approve$/);
      if (release && method === 'POST') {
        fake.released.push(release[1]);
        return json({ ok: true });
      }
      if (/\/chat(\/read)?$/.test(path)) return json({ agent: null, thread: [] });
      if (path.startsWith('/api/desk/') && method === 'GET') return json({ thread: [], library: [] });
      return route.abort();
    });
    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    await page.locator('.desk-v1-calendar-home [data-home-filter="review"]').click();
    await page.locator('[data-rq-card="one-v"]').waitFor();
    await work(page, fake);
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}

export async function passcode(page) {
  const input = page.locator('[id^="hp-passcode-"]');
  await input.fill(PASS);
  await input.press('Enter');
  await input.waitFor({ state: 'detached' });
}
// Every attachment under `node` has been drawn.
export const drawn = (page, selector) => page.waitForFunction((sel) => {
  const media = [...document.querySelectorAll(`${sel} img, ${sel} video`)];
  return media.length && media.every((el) => (el.tagName === 'IMG' ? el.complete && el.naturalWidth > 0 : el.readyState >= 2));
}, selector);
