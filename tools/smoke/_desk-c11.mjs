import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';

export const root = fileURLToPath(new URL('../../', import.meta.url));
export const day = '2026-12-09';
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const projectRows = Array.from({ length: 24 }, (_, i) => ({
  id: 'p' + i, name: i === 0 ? 'Clayrune' : 'Project ' + i,
  state: 'active', status: 'active', activity_log: [], backlog: [], presence: {},
}));
const accountRows = [
  ['x', 'X · Clayrune'], ['linkedin', 'LinkedIn · Clayrune'], ['blog', 'Blog · Clayrune'],
  ['youtube', 'YouTube · Clayrune'], ['instagram', 'Instagram · Clayrune'], ['x', 'Offline'],
].map(([platform, label], i) => ({ id: 'a' + i, platform, label, identity: label, connected: i < 5, capability: 'manual' }));
const campaignRows = ['In their own words', 'Mobile Test campaign'].map((title, i) => ({
  id: 'c' + i, projectId: 'p' + i, state: 'active', plan: { title, accounts: ['a1'] },
}));

export async function eachViewport(run, { oneProject = false, setUp, seed, apiFixture, themes = ['warm'] } = {}) {
  const browser = await chromium.launch({ headless: true });
  try {
    for (const [width, tone] of [1440, 390].flatMap((width) => themes.map((tone) => [width, tone]))) {
      const context = await browser.newContext({
        viewport: { width, height: width === 390 ? 844 : 900 },
        timezoneId: width === 390 ? 'Asia/Tokyo' : 'America/Los_Angeles',
        isMobile: width === 390, hasTouch: width === 390,
      });
      try {
        const page = await context.newPage();
        page.setDefaultTimeout(8000);
        const errors = [], writes = [], pieces = [];
        const projects = structuredClone(oneProject ? projectRows.slice(0, 1) : projectRows);
        const accounts = structuredClone(accountRows);
        const campaigns = structuredClone(oneProject ? campaignRows.slice(0, 1) : campaignRows);
        const fixture = { projects, campaigns, accounts, pieces };
        seed?.(fixture);
        const intercept = setUp?.(fixture);
        page.on('pageerror', (error) => errors.push(error.message));
        await page.clock.setFixedTime(new Date('2026-12-07T09:00-08:00'));
        await page.addInitScript((tone) => localStorage.setItem('mc_tone', tone), tone);
        await page.route('**/*', (route) => {
          const req = route.request();
          const path = new URL(req.url()).pathname;
          const method = req.method();
          const json = (body, status = 200) => route.fulfill({ json: body, status });
          const handled = intercept?.({ path, method, req, json });
          if (handled) return handled;
          if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
          if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
          if (path === '/api/config') return json({ desk_v1_live: true, user_timezone: 'America/Los_Angeles' });
          if (path === '/api/update-ping/status') return json({ disclosed: true, enabled: false });
          if (path === '/api/projects') return json(projects);
          if (path === '/api/local-auth/status') return json({ configured: true });
          const intercepted = apiFixture?.({ method, path, req, fixture, writes });
          if (intercepted) return json(intercepted.body, intercepted.status);
          if (path === '/api/desk/workspace') return json({ projects, campaigns, accounts, pieces });
          if (method === 'GET' && path.startsWith('/api/')) return json([]);
          if (!path.startsWith('/api/desk/')) return route.abort();
          const body = req.postDataJSON();
          writes.push({ method, path, body });
          if (method === 'POST' && path === '/api/desk/pieces') {
            const camp = campaigns.find((c) => c.id === body.campaign_id);
            const projectId = camp?.projectId || body.project_id;
            assert(projects.some((p) => p.id === projectId));
            assert(!pieces.some((f) => f.id === body.id));
            const fam = { id: body.id, projectId, campaignId: body.campaign_id, kind: body.kind,
              title: body.kind[0].toUpperCase() + body.kind.slice(1) + (pieces.length + 1), body: body.body,
              versions: [], assets: [], plannedAt: body.planned_at };
            pieces.push(fam);
            return json(fam, 201);
          }
          const [, id, versionPath, vid] = path.match(/^\/api\/desk\/pieces\/([^/]+)(\/versions)?(?:\/([^/]+))?$/) || [];
          const fam = pieces.find((f) => f.id === id);
          if (!fam) return json({ error: 'Piece not found' }, 404);
          if (versionPath && method === 'POST') {
            assert(accounts.some((c) => c.id === body.account_id));
            fam.versions.push({ id: body.id, channelId: body.account_id, state: 'drafting', revision: 0 });
          } else if (versionPath && method === 'PATCH') {
            const v = fam.versions.find((v) => v.id === vid);
            if ('scheduled_at' in body) v.publishAt = body.scheduled_at;
            if ('state' in body) v.state = body.state;
          } else if (method === 'PATCH') {
            if ('campaign_id' in body) {
              const camp = campaigns.find((c) => c.id === body.campaign_id);
              if (body.campaign_id && camp?.projectId !== fam.projectId) return json({ error: 'Campaign not found on this project' }, 404);
              fam.campaignId = body.campaign_id;
              for (const v of fam.versions) {
                if (['approved', 'scheduled'].includes(v.state)) v.state = 'needs_review';
                v.approved = null;
              }
            }
            if ('body' in body) fam.body = body.body;
            if ('draft_status' in body) fam.draft = { status: body.draft_status };
          } else return json({ error: 'Unexpected Desk write' }, 400);
          return json(fam);
        });
        const openDesk = async () => {
          await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
          await deskLoaded(page);
          await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
          await page.evaluate(() => window.sidebarNav('social'));
          await page.locator('.desk-v1-calendar-home').waitFor();
          if (width === 1440) await page.locator('[data-modal-id="__desk"] .modal-maximize').click();
        };
        await openDesk();
        const home = page.locator('.desk-v1-calendar-home');
        const editor = page.locator('[data-composer]');
        const headerNew = async () => {
          await home.locator('[data-home-new-post=""]').click();
          await page.locator('[data-new-kind="post"]').click();
          await editor.waitFor();
        };
        const dayNew = async () => {
          if (width === 390) await home.locator(`[data-home-day-pick="${day}"]`).click();
          await home.locator(`[data-home-new-post="${day}"]`).click();
          await page.locator('[data-new-kind="post"]').click();
          await editor.waitFor();
        };
        const close = async () => {
          await editor.locator('[data-composer-close]').click();
          await editor.waitFor({ state: 'detached' });
        };
        const save = async () => {
          await editor.locator('[data-composer-save]').click();
          await page.waitForFunction(() => document.querySelector('[data-composer-status]')?.textContent === 'Saved');
        };
        const project = async (id) => {
          await editor.locator('[data-composer-project-change]').click();
          await editor.locator(`[data-composer-project-choice="${id}"]`).click();
        };
        const campaign = async (id) => {
          await editor.locator('[data-composer-campaign]').click();
          await editor.locator(`[data-composer-campaign-choice="${id}"]`).click();
        };
        await run({ width, tone, page, home, editor, pieces, writes, headerNew, dayNew, close, save, project, campaign, openDesk });
        assert.deepEqual(errors, []);
        assert.equal(writes.some((w) => /approve|publish/.test(w.path)), false);
      } finally {
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
}
