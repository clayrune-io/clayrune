#!/usr/bin/env node
// A refused price check must say why AT "Render selected" (2026-12-13: seven picture
// scenes on Seedance, a disabled button and no reason seen). Real Studio page, mocked APIs.
// RUN   cd tools/smoke && node desk-studio-render-refusal.mjs
import { readFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadFixtures, workspaceFromFixtures, installDemoFixtures } from './desk-v1-fixture-api.mjs';
import { loadStaticJsCss, deskLoaded } from './_static.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const INDEX = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
const ORIGIN = 'http://mc.smoke.test';
const STATIC = loadStaticJsCss(REPO_ROOT);

const WHY = 'Higgsfield has not supplied a usable picture contract for this model';
const model = (model_id, label, inputs) => ({ model_id, label, kind: 'video', aspect_ratios: ['16:9', '9:16'], inputs });
const ENGINES = [
  { id: 'higgsfield_mcp', label: 'Higgsfield', currency: 'credits', connected: { ready: true }, job_limit_credits: 100,
    models: [model('seedance_2_5', 'Seedance 2.5', { first_frame: false, reference_images_max: 0 })] },
  { id: 'google', label: 'Google Veo', currency: 'usd', connected: { ready: true }, job_limit_usd: 10,
    models: [model('veo-fast', 'Veo 3.1 Fast', { first_frame: true, reference_images_max: 4 }),
      model('veo-lite', 'Veo 3.1 Lite', { first_frame: true, reference_images_max: 0 })] },
];

// The real refusal: every scene but the board's first carries a picture, and the
// server numbers scenes within the SELECTION it was asked to price.
function estimate(srv, body) {
  // The page can ask before its first save has arrived. The real route then prices an
  // empty board (mc/desk_render_scenes.selected_board, desk_engines._plan_render).
  const board = (Object.values(srv.boards)[0]?.scenes || []).map((s) => s.id);
  const ids = body.scene_ids || board;
  const unknown = ids.filter((id) => !board.includes(id));
  if (unknown.length) return [{ error: 'A selected scene was removed. Select scenes again.', code: 'scene_not_found', scene_ids: unknown }, 409];
  if (!ids.length) return [{ error: 'this storyboard has no scenes to render: add one first', code: 'no_scenes' }, 409];
  const problems = body.engine_id === 'google' ? [] : ids
    .map((id, i) => (board.indexOf(id) > 0 ? `scene ${i + 1} (untitled) cannot use this picture: ${WHY}` : null))
    .filter(Boolean);
  if (problems.length) return [{ error: problems.join('; '), code: 'invalid_input', problems }, 400];
  const price = body.engine_id === 'google' ? { usd: ids.length * 0.25 } : { usd: 0, credits: ids.length * 6 };
  return [{ estimate: price, plan: { clips: ids.length }, refusal: null, board_fingerprint: JSON.stringify(ids) }, 200];
}

function makeServer() {
  const fx = loadFixtures();
  const projects = fx.projects.map((p) => ({ id: p.id, name: p.name, state: 'active', roster: [], presence: { replies: 'drafts', desk_agent: null, state: 'active' } }));
  const pieces = fx.families.map((f) => JSON.parse(JSON.stringify(f)));
  const srv = { log: [], boards: {}, fx };
  srv.workspace = () => ({ ...workspaceFromFixtures(fx), projects, pieces });
  srv.out = (key) => srv.boards[key] || { rev: 0, scenes: [], pending_edits: [], title: '' };
  return srv;
}

async function newPage(browser, { srv, viewport }) {
  const ctx = await browser.newContext({ viewport });
  const page = await ctx.newPage();
  await installDemoFixtures(page);
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  await page.route('**/*', async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const method = req.method();
    const J = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/' || path === '/index.html') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX });
    if (STATIC[path]) return route.fulfill({ status: 200, contentType: STATIC[path][0], body: STATIC[path][1] });
    if (path === '/api/projects') return J(srv.fx.projects.map((p) => ({
      id: p.id, name: p.name, status: 'active', domain: 'general', emoji: '🧪', description: '', summary: '', current_task: 'Idle',
      next_action: '', blocked: false, blocked_reason: null, activity_log: [], backlog: [], project_path: '/smoke/' + p.id,
      last_updated: '2026-09-09T00:00:00Z', last_updated_relative: 'today', last_completed: null, live_agent: null, display_order: 0,
      provider: 'claude', use_streaming_agent: true, roster: [],
    })));
    if (path === '/api/config') return J({ desk_v1: true, desk_v1_live: true, user_timezone: '' });
    if (path === '/api/characters') return J([]);
    if (path === '/api/local-auth/status') return J({ configured: true });
    if (path === '/api/desk/engines') return J({ engines: ENGINES });
    if (path === '/api/desk/engines/render/estimate') {
      srv.log.push(['estimate', req.postDataJSON().engine_id]);
      return J(...estimate(srv, req.postDataJSON()));
    }
    if (path === '/api/desk/engines/renders' && method === 'GET') return J({ render: null });
    if (path === '/api/desk/engines/renders') { srv.log.push(['PAID']); return route.abort(); }
    if (!path.startsWith('/api/desk/')) return route.abort();
    if (path === '/api/desk/workspace') return J(srv.workspace());
    if (path === '/api/desk/materials') return J({ library: { video: [], image: [] }, articles: [], online: { video: [], image: [] }, recent: [] });
    if (path === '/api/desk/studio/storyboards') return J({ storyboards: [] });
    const m = path.match(/^\/api\/desk\/(pieces|studio)\/([^/]+)\/storyboard$/);
    if (m) {
      const key = `${m[1]}:${m[2]}`;
      if (method === 'GET') return J(srv.out(key));
      if (method === 'PUT') {
        const body = req.postDataJSON(), cur = srv.out(key);
        if (body.rev !== cur.rev) return J({ error: 'rev', problems: [] }, 409);
        srv.boards[key] = { rev: cur.rev + 1, title: body.title || cur.title, scenes: body.scenes, pending_edits: body.pending_edits || [] };
        return J(srv.out(key));
      }
    }
    return route.abort();
  });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
  await page.evaluate(() => window.sidebarNav('social'));
  await page.waitForSelector('.modal-window[data-modal-id="__desk"] .desk-v1-shell', { timeout: 8000 });
  return { ctx, page, pageErrors };
}

const settle = (page, pred, arg) => page.waitForFunction(pred, arg, { timeout: 8000 });
let bad = 0;
const check = (ok, what) => { console[ok ? 'log' : 'error'](`${ok ? 'PASS' : 'FAIL'} ${what}`); if (!ok) bad++; };
const OUT = resolve(REPO_ROOT, '_scratch/render-refusal');
mkdirSync(OUT, { recursive: true });
const browser = await chromium.launch();
try {
  for (const [w, h] of [[1440, 900], [390, 844]]) {
    const srv = makeServer();
    const { ctx, page, pageErrors } = await newPage(browser, { srv, viewport: { width: w, height: h } });
    await settle(page, () => window.DeskV1Store.state().campaigns.length > 0);
    await page.evaluate(() => window.deskV1Nav('studio', {}));
    await page.waitForSelector('[data-studio-new="video"]', { timeout: 8000 });
    await page.evaluate(() => window.deskV1Nav('studio-create', { kind: 'video' }));
    await page.waitForSelector('[data-studio-create][data-kind="video"] [data-storyboard]', { timeout: 8000 });
    for (let i = 0; i < 7; i++) {
      await page.click('[data-scene-add]');
      await settle(page, (n) => document.querySelectorAll('[data-storyboard] .desk-v1-sb-scene').length === n, i + 1);
    }
    const boxes = page.locator('[data-storyboard] [data-scene-render-select]');
    const button = page.locator('[data-scene-render-selected]');
    const reason = page.locator('[data-scene-render-reason]');
    const says = (text) => settle(page, (t) => (document.querySelector('[data-scene-render-reason]')?.textContent || '').includes(t), text);
    await page.waitForSelector('[data-scene-render-selected]');
    await says('Tick Select');
    check(await button.isDisabled(), `${w}: nothing ticked, the off button says what to do`);

    await boxes.nth(2).check(); await boxes.nth(4).check();
    await says('pictures on scenes');
    check((await reason.textContent()).includes('scenes 3 and 5.'), `${w}: a subset names the board's cards, not the server's 1 and 2`);

    for (let i = 0; i < 7; i++) await boxes.nth(i).check();
    await says('2, 3, 4, 5, 6 and 7');
    const text = await reason.textContent();
    check(text.includes('Seedance 2.5 can’t use the pictures on scenes 2, 3, 4, 5, 6 and 7'), `${w}: names all six refused scenes and the model`);
    check(text.includes('Remove those pictures') && text.includes('pick a model that takes pictures'), `${w}: says what to do`);
    check(await button.isDisabled(), `${w}: no quote, so Render selected stays off`);
    await button.hover({ force: true });
    await page.waitForTimeout(250);
    const look = await button.evaluate((e) => ({ opacity: Number(getComputedStyle(e).opacity), bg: getComputedStyle(e).backgroundColor,
      accent: (() => { const p = document.createElement('i'); p.style.background = 'var(--accent)'; document.body.append(p); const c = getComputedStyle(p).backgroundColor; p.remove(); return c; })() }));
    check(look.opacity < 0.6 && look.bg !== look.accent, `${w}: the off button looks off, hovered or tapped`);
    await page.evaluate(() => document.querySelector('[data-scene-render-selected]').scrollIntoView({ block: 'center' }));
    await page.waitForTimeout(300);
    const [b, r] = [await button.boundingBox(), await reason.boundingBox()];
    const gap = r.y - (b.y + b.height);
    check(gap >= 0 && gap < 70 && r.y < h && r.x >= 0 && r.x + r.width <= w, `${w}: reason is right under the button row and on screen (gap ${Math.round(gap)}px)`);
    const line = await page.locator('[data-eng-reason]').textContent();
    check(line.split(WHY).length === 2 && line.includes('scenes 2, 3, 4, 5, 6 and 7'), `${w}: the engine panel says it once, not once per scene`);
    check(!(await page.locator('[data-scene-render-note]').textContent()).includes('contract'), `${w}: the reason is said once`);
    check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${w}: fits the viewport`);
    await page.screenshot({ path: resolve(OUT, `selected_${w}.png`) });

    await page.locator('[data-storyboard] [data-scene-render-one]').nth(3).click();
    const card = page.locator('[data-storyboard] .desk-v1-sb-scene').nth(3).locator('[data-scene-render-card-reason]');
    await card.waitFor();
    check((await card.textContent()).includes('can’t use this picture'), `${w}: Render this scene says why on its own card`);
    await card.scrollIntoViewIfNeeded();
    await page.screenshot({ path: resolve(OUT, `card_${w}.png`) });

    check(srv.log.every((e) => e[1] === 'higgsfield_mcp'), `${w}: the engine is never switched on its own`);
    await page.locator('[data-scene-render-switch]', { hasText: 'Veo 3.1 Lite (dollars)' }).click();
    await settle(page, () => !document.querySelector('[data-scene-render-selected]').disabled);
    check((await button.textContent()).includes('$1.75') && await reason.count() === 0, `${w}: one click switches model, prices all 7, clears the reason`);
    check(await page.locator('[data-eng-model]').inputValue() === 'veo-lite', `${w}: the picker shows the model switched to`);
    check(srv.log.every((e) => e[0] !== 'PAID') && await page.locator('[data-modal-id^="__human-proof-"]').count() === 0, `${w}: nothing paid and no passcode asked`);
    check(pageErrors.length === 0, `${w}: no browser exceptions ${pageErrors.join('; ')}`);
    await ctx.close();
  }
} finally { await browser.close(); }
console.log(bad ? `FAIL (${bad})` : 'PASS');
process.exitCode = bad ? 1 : 0;
