#!/usr/bin/env node
// Studio video render: the panel starts on a model Clayrune can render, and when
// a price-only model is picked, the scene buttons say why they are off.
//
// Pins the 2026-12-13 bug (board studio-mxljs7m01): Higgsfield's discovered video
// list leads with its "auto" alias, labelled "Seedance 2.5" and render_supported
// false. The panel started there, so Render and all eight "Render this scene"
// buttons were disabled; the scene buttons gave no reason and the panel's reason
// read "can price Seedance 2.5 ... Models it can render: Seedance 2.5 (video)".
//
// Mocked server. Reaches the passcode prompt and cancels it; any POST to
// /api/desk/engines/renders fails the run.
// RUN   cd tools/smoke && node desk-studio-render-default-model.mjs
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss, deskLoaded } from './_static.mjs';

const root = resolve(fileURLToPath(new URL('../..', import.meta.url)));
const assets = loadStaticJsCss(root);
const html = readFileSync(resolve(root, 'static/index.html'), 'utf8');
let failed = 0;
const check = (yes, label) => { console[yes ? 'log' : 'error'](`${yes ? 'PASS' : 'FAIL'} ${label}`); if (!yes) failed++; };

// Shape of GET /api/desk/engines/higgsfield_mcp/models?kind=video on 2026-12-13 (trimmed).
const base = { kind: 'video', aspect_ratios: ['16:9', '9:16', '1:1'], inputs: {}, price: { state: 'unknown' }, quote_supported: true, resolutions: [] };
const MODELS = [
  { ...base, model_id: 'auto', label: 'Seedance 2.5', render_supported: false },
  { ...base, model_id: 'seedance_2_5', label: 'Seedance 2.5 (video)', render_supported: true },
  { ...base, model_id: 'magi_2', label: 'Magi 2', render_supported: false },
  { ...base, model_id: 'kling3_0', label: 'Kling 3.0 (video)', render_supported: true },
];
const SCENES = ['sc-1', 'sc-2', 'sc-3'];

const browser = await chromium.launch();
try {
  for (const width of [1440, 390]) {
    const context = await browser.newContext({ viewport: { width, height: 950 } });
    const page = await context.newPage();
    const errors = [], estimates = [], quotes = [], paid = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.route('**/*', async route => {
      const req = route.request(), path = new URL(req.url()).pathname;
      const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: html });
      if (assets[path]) return route.fulfill({ contentType: assets[path][0], body: assets[path][1] });
      if (path === '/api/desk/engines') return json({ engines: [{ id: 'higgsfield_mcp', label: 'Higgsfield (sign in)', currency: 'credits',
        job_limit_credits: 500, connected: { ready: true }, model_discovery: true, models: [] }] });
      if (path.endsWith('/models/quote')) { quotes.push(req.postDataJSON()); return json({ price: { state: 'quoted', credits: 231 }, note: 'Text-only quote.' }); }
      if (path.endsWith('/models')) return json({ models: MODELS, cached: true });
      if (path === '/api/desk/engines/render/estimate') {
        const body = req.postDataJSON(); estimates.push(body);
        const n = (body.scene_ids || SCENES).length;
        return json({ currency: 'credits', estimate: { credits: 28 * n, usd: 0 }, plan: { clips: n }, refusal: null, job_limit_credits: 500 });
      }
      if (path === '/api/desk/engines/renders' && req.method() === 'POST') { paid.push(req.postDataJSON()); return route.abort(); }
      if (path === '/api/desk/engines/renders') return json({ render: null });
      if (path === '/api/projects') return json([]);
      if (path === '/api/local-auth/status') return json({ configured: true });
      return json({});
    });
    await page.goto('http://mc.smoke.test');
    await deskLoaded(page);
    await page.waitForFunction(() => window.DeskV1Engines && window.humanProofFetch);
    await page.evaluate((ids) => {
      // Hide the app, but not the modal layer the passcode prompt opens in.
      for (const child of document.body.children) if (!child.querySelector('.modal-window') && !child.classList.contains('modal-layer')) child.style.display = 'none';
      document.body.insertAdjacentHTML('afterbegin', `<div id="t"><ol id="scenes">${ids.map((id) =>
        `<li class="desk-v1-sb-scene" data-scene-id="${id}">${id}</li>`).join('')}</ol><div id="panel"></div></div>`);
      window.DeskV1Engines.mountVideoRender(document.getElementById('panel'), {
        owner: { kind: 'studio', id: 'studio-smoke-default' }, projectId: 'p1', sceneRoot: document.getElementById('scenes') });
    }, SCENES);
    await page.waitForSelector('[data-eng-usd]');
    const btn = page.locator('[data-eng-render-btn]');
    const one = page.locator('[data-scene-render-one]').first();

    // 1. Starts on the first RENDERABLE model, not the vendor's "auto" alias.
    check(await page.locator('[data-eng-model]').inputValue() === 'seedance_2_5', `${width}: panel starts on Seedance 2.5 (video), not "auto" (${await page.locator('[data-eng-model]').inputValue()})`);
    check(estimates.at(-1)?.model_id === 'seedance_2_5' && quotes.length === 0, `${width}: the first price is a render estimate for seedance_2_5, not a quote-only read`);
    check(await btn.isEnabled(), `${width}: whole-video Render is on (${(await btn.textContent()).trim()})`);
    check(await page.locator('[data-eng-why]').count() === 0, `${width}: no "why off" line while Render is on`);
    check(await one.isEnabled(), `${width}: "Render this scene" is on`);
    check(await page.locator('[data-scene-render-why]').count() === 0, `${width}: no scene "why off" line while scenes are on`);

    // 2. Render this scene: first click prices, second opens the passcode prompt. Cancel.
    await one.click();
    await page.waitForFunction(() => /28 credits/.test(document.querySelector('[data-scene-render-one]')?.textContent || ''));
    check(JSON.stringify(estimates.at(-1).scene_ids) === '["sc-1"]', `${width}: first click priced scene sc-1 only`);
    const modal = page.locator('[data-modal-id^="__human-proof-"]');
    await one.click(); await modal.waitFor();
    check((await modal.textContent()).includes('1 selected scene for 28 credits'), `${width}: second click opens the passcode prompt with the price`);
    await modal.locator('.btn-secondary').click();
    await modal.waitFor({ state: 'detached' });
    check(paid.length === 0, `${width}: cancelling the passcode sends no render`);

    // 3. Whole video: Render opens the passcode prompt too. Cancel.
    await btn.click(); await modal.waitFor();
    check((await modal.textContent()).includes('Render this video') && (await modal.textContent()).includes('84 credits'), `${width}: whole-video Render opens the passcode prompt at the shown price`);
    await modal.locator('.btn-secondary').click();
    await modal.waitFor({ state: 'detached' });
    await page.waitForFunction(() => !document.querySelector('[data-eng-render-btn]')?.textContent.includes('Rendering'));

    // 4. Picking the price-only alias: everything off, and the page says why.
    await page.selectOption('[data-eng-model]', 'auto');
    await page.waitForSelector('[data-eng-why][data-code="not_renderable"]');
    const why = await page.locator('[data-eng-why]').textContent();
    check(await btn.isDisabled(), `${width}: Render is off for the price-only alias`);
    check(why.includes('Seedance 2.5 (auto)') && why.includes('Models it can render: Seedance 2.5 (video) and Kling 3.0 (video)'),
      `${width}: panel reason names the alias by id, so it does not contradict itself (${why})`);
    check(await one.isDisabled(), `${width}: "Render this scene" is off for the alias`);
    const sceneWhy = page.locator('[data-scene-render-why]');
    check(await sceneWhy.count() === 1 && await sceneWhy.isVisible() && (await sceneWhy.textContent()).includes('Seedance 2.5 (auto)'),
      `${width}: the scene toolbar says why its buttons are off (${await sceneWhy.count() ? await sceneWhy.textContent() : 'none'})`);
    check((await one.getAttribute('title') || '').includes('cannot generate'), `${width}: the disabled scene button carries the reason as a tooltip`);

    // 5. Back to a renderable model: the scene reason clears.
    await page.selectOption('[data-eng-model]', 'kling3_0');
    await page.waitForFunction(() => !document.querySelector('[data-eng-render-btn]')?.disabled);
    check(await page.locator('[data-scene-render-why]').count() === 0 && await one.isEnabled(), `${width}: picking Kling 3.0 turns scenes back on, reason gone`);

    check(paid.length === 0, `${width}: nothing was submitted`);
    check(errors.length === 0, `${width}: zero page errors (${errors.join('; ')})`);
    await context.close();
  }
} finally {
  await browser.close();
}
process.exitCode = failed ? 1 : 0;
