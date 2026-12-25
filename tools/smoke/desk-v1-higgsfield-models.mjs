#!/usr/bin/env node
// Studio's picker with Higgsfield models resolved from their contracts (MC-1303).
// Real engine panel, fixture catalogue; no vendor, no server, nothing paid.
// Set SHOTS=<folder> to write a screenshot per width.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { resolve, join } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss, deskLoaded } from './_static.mjs';

const root = resolve(fileURLToPath(new URL('../..', import.meta.url)));
const assets = loadStaticJsCss(root);
const html = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const shots = process.env.SHOTS || '';
let failed = 0;
const check = (yes, label) => { console[yes ? 'log' : 'error'](`${yes ? 'PASS' : 'FAIL'} ${label}`); if (!yes) failed++; };
const unread = (model_id, label) => ({ model_id, label, kind: 'video', price: { state: 'unknown' },
  quote_supported: true, render_supported: false, contract_state: 'unread', inputs: {},
  why: 'Clayrune has not read what Higgsfield says about this model yet' });
const inputs = { text: true, first_frame: true, picture_ready: true };
const browser = await chromium.launch();
try {
  for (const width of [1440, 390]) {
    const context = await browser.newContext({ viewport: { width, height: 950 } });
    const page = await context.newPage();
    const errors = [], contracts = [], quotes = [], posts = [];
    page.on('pageerror', e => errors.push(`${e.message} @ ${(e.stack || '').split('\n')[1] || ''}`));
    const engines = [{ id: 'higgsfield_mcp', label: 'Higgsfield', currency: 'credits', connected: { ready: true },
      model_discovery: true, models: [{ model_id: 'kling3_0', label: 'Kling 3.0', kind: 'video', inputs }] }];
    const models = () => [
      { model_id: 'kling3_0', label: 'Kling 3.0', kind: 'video', price: { state: 'unknown' }, quote_supported: true,
        render_supported: true, inputs },
      unread('cinematic_studio_video_v2', 'Cinema Studio Video (cinematic studio video v2)'),
      { ...unread('video_upscale', 'Video Upscale'), contract_state: 'video_tool', why: 'Works on a video you already have' },
      unread('needs_setting', 'Studio <Clip>'),
    ];
    await page.route('**/*', async route => {
      const req = route.request(), url = new URL(req.url()), path = url.pathname;
      const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: html });
      if (assets[path]) return route.fulfill({ contentType: assets[path][0], body: assets[path][1] });
      if (path === '/api/desk/engines') return json({ engines });
      if (path === '/api/desk/engines/renders' && req.method() === 'GET') return json({ render: null });
      if (path.endsWith('/models/contract')) {
        const id = url.searchParams.get('model_id');
        contracts.push(id);
        if (id === 'needs_setting') return json({ model_id: id, render_supported: false, contract_state: 'refused',
          why: 'This model needs a setting Clayrune does not fill (style_id)' });
        return json({ model_id: id, render_supported: true, contract_state: 'renderable', why: '', inputs,
          durations_sec: [5, 10], aspect_ratios: ['16:9', '9:16'] });
      }
      if (path.endsWith('/models/quote')) {
        quotes.push(req.postDataJSON().model_id);
        return json({ price: { state: 'quoted', credits: 12 }, note: 'Text-only quote; pictures omitted.' });
      }
      if (path.endsWith('/models')) return json({ models: models(), cached: true });
      if (path === '/api/desk/engines/render/estimate') {
        const id = req.postDataJSON().model_id;
        return json({ estimate: { credits: 40, usd: 0,
          changes: id === 'kling3_0' ? undefined : ['One: made 10 s long (the scene is set to 7 s)'] } });
      }
      if (req.method() === 'POST' && /\/api\/desk\/engines\//.test(path)) { posts.push(path); return json({}); }
      if (path === '/api/desk/studio/smoke/storyboard') return json({ scenes: [{ id: 's1', label: 'One', line: 'Scene', duration_sec: 7 }] });
      if (path === '/api/projects') return json([]);
      if (path === '/api/local-auth/status') return json({ configured: true });
      return json({});
    });
    await page.goto('http://mc.smoke.test');
    await deskLoaded(page);
    await page.waitForFunction(() => window.DeskV1Engines);
    await page.evaluate(() => {
      document.body.innerHTML = '<span id="refresh-timer" hidden></span><div style="width:100%;height:100vh;overflow:auto"><div id="scene-root" style="max-width:640px"><div class="desk-v1-sb-scene" data-scene-id="s1">Scene one</div></div><div id="panel" style="max-width:640px;padding:12px"></div></div>';
      window.DeskV1Engines.mountVideoRender(document.getElementById('panel'), {
        owner: { kind: 'studio', id: 'smoke' }, projectId: 'p1', getStoryboard: () => ({ scenes: [{ id: 's1' }] }),
        sceneRoot: document.getElementById('scene-root'),
      });
    });
    const usd = () => page.waitForSelector('[data-eng-usd]').then(e => e.textContent());
    await usd();
    check(contracts.length === 0, `${width}: opening the picker reads no contract`);
    const options = await page.locator('[data-eng-model] option').allTextContents();
    check(options[1] === 'Cinema Studio Video (cinematic studio video v2)', `${width}: an unread model carries no mark (${options[1]})`);
    check(options[2] === 'Video Upscale · works on a video you already have', `${width}: a video tool says what it is (${options[2]})`);

    await page.selectOption('[data-eng-model]', 'cinematic_studio_video_v2');
    await page.waitForSelector('[data-eng-changes]');
    check(contracts.join() === 'cinematic_studio_video_v2', `${width}: choosing a model reads its contract once (${contracts.join()})`);
    check((await page.locator('[data-eng-changes]').textContent()).includes('made 10 s long'), `${width}: the changed length is shown before Render`);
    check(await page.locator('[data-eng-render-btn]').isEnabled(), `${width}: a renderable contract turns Render on`);
    check(await page.locator('[data-scene-render-one]').isEnabled(), `${width}: and turns "Render this scene" on`);
    check(quotes.length === 0, `${width}: it uses the picture-aware price, not the text-only quote`);
    if (shots) await page.screenshot({ path: join(shots, `mc1303-renderable-${width}.png`) });

    await page.selectOption('[data-eng-model]', 'video_upscale');
    await page.waitForSelector('[data-eng-why][data-code="not_renderable"]');
    await page.waitForFunction(() => !document.querySelector('[data-eng-estimate]')?.textContent.includes('Pricing'));
    check((await page.locator('[data-eng-why]').textContent()).startsWith('Works on a video you already have'), `${width}: video tool reason is plain`);
    check(await page.locator('[data-eng-render-btn]').isDisabled(), `${width}: a video tool cannot Render`);
    check(contracts.length === 1 && quotes.length === 0, `${width}: a video tool is neither read nor priced`);
    if (shots) await page.screenshot({ path: join(shots, `mc1303-video-tool-${width}.png`) });

    await page.selectOption('[data-eng-model]', 'needs_setting');
    await page.waitForFunction(() => document.querySelector('[data-eng-why]')?.textContent.includes('style_id'));
    await page.waitForSelector('[data-eng-usd]');
    check((await page.locator('[data-eng-why]').textContent()).startsWith('Studio <Clip>:'), `${width}: refusal names the model, vendor label shown as text`);
    check((await page.locator('[data-eng-reason]').count()) === 0, `${width}: the reason is not repeated in the price line`);
    check(await page.locator('[data-eng-render-btn]').isDisabled(), `${width}: a refused contract cannot Render`);
    check(await page.locator('[data-scene-render-one]').isDisabled(), `${width}: nor render one scene`);
    if (shots) await page.screenshot({ path: join(shots, `mc1303-refused-${width}.png`) });
    check(posts.length === 0, `${width}: nothing was submitted (${posts.join()})`);
    check(errors.length === 0, `${width}: zero page errors (${errors.join('; ')})`);
    await context.close();
  }
} finally {
  await browser.close();
}
process.exitCode = failed ? 1 : 0;
