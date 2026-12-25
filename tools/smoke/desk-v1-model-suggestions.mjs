#!/usr/bin/env node
// "Suggest a model" above the Studio's picker (MC-1304). Real engine panel,
// scene panel and storyboard store; every network answer is made up here, so no
// vendor, no server, nothing paid. Set SHOTS=<folder> for screenshots.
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
const inputs = { text: true, first_frame: true, picture_ready: true };
const model = (model_id, label) => ({ model_id, label, kind: 'video', price: { state: 'unknown' },
  quote_supported: true, render_supported: true, inputs });
const COST = { faces: 30, cheap: 3, other: 20 };
const LABELS = { faces: 'Faces <img src=x onerror=window.pwned=1>', cheap: 'Cheap', other: 'Other' };

const browser = await chromium.launch();
try {
  for (const width of [1440, 390]) {
    const context = await browser.newContext({ viewport: { width, height: 950 } });
    const page = await context.newPage();
    const errors = [], asked = [], priced = [], renders = [];
    let board = [{ id: 's1', label: 'One', line: 'A man walks.', duration_sec: 5, picture: null },
      { id: 's2', label: 'Two', line: 'The man sits.', duration_sec: 5, picture: null }];
    let fail = false, gate = null;
    page.on('pageerror', e => errors.push(e.message));
    const engines = [{ id: 'higgsfield_mcp', label: 'Higgsfield', currency: 'credits', connected: { ready: true },
      model_discovery: true, models: [model('kling3_0', 'Kling 3.0')] }];
    await page.route('**/*', async route => {
      const req = route.request(), url = new URL(req.url()), path = url.pathname;
      const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: html });
      if (assets[path]) return route.fulfill({ contentType: assets[path][0], body: assets[path][1] });
      if (path === '/api/desk/engines') return json({ engines });
      if (path === '/api/desk/engines/renders' && req.method() === 'GET') return json({ render: null });
      if (path === '/api/desk/engines/renders') { renders.push(req.postDataJSON()); return json({}); }
      if (path.endsWith('/models/suggest')) {
        const body = req.postDataJSON(); asked.push(body);
        if (fail) return json({ error: 'Higgsfield did not answer.', code: 'engine' }, 502);
        return json({ basis: 'b1', story: '', note: '',
          scenes_seen: board.filter(s => body.scene_ids.includes(s.id)).map(s => [s.id, s.label, s.line, s.duration_sec, '']),
          finalists: Object.keys(COST).map(id => ({ model_id: id, label: LABELS[id] })) });
      }
      if (path.endsWith('/models/suggest/price')) {
        const body = req.postDataJSON(); priced.push(body);
        if (gate) await gate;
        const row = { model_id: body.model_id, credits: COST[body.model_id], picture_pending: false, over_limit: false, longer: false };
        const out = { basis: body.basis, priced: row };
        if (body.priced.length + 1 === body.model_ids.length) {
          Object.assign(out, { note: '', cards: [
            { model_id: 'faces', label: LABELS.faces, title: 'Best match', credits: 30, reason: 'Higgsfield describes it as "facial". Your scenes need people.' },
            { model_id: 'cheap', label: LABELS.cheap, title: 'Best value', credits: 3, reason: 'Lowest price of the 3 priced, from a free Higgsfield price check.' },
            { model_id: 'other', label: LABELS.other, title: 'Another option', credits: 20, reason: 'Its Higgsfield settings cover these scenes.' }] });
        }
        return json(out);
      }
      if (path.endsWith('/models')) {
        return json({ models: [model('kling3_0', 'Kling 3.0'), ...Object.keys(COST).map(id => model(id, LABELS[id]))], cached: true });
      }
      if (path === '/api/desk/engines/render/estimate') return json({ estimate: { credits: 40, usd: 0 } });
      if (path === '/api/desk/studio/smoke/storyboard') {
        if (req.method() === 'PUT') board = req.postDataJSON().scenes;
        return json({ rev: 1, scenes: board, pending_edits: [], story: '' });
      }
      if (path === '/api/projects') return json([]);
      if (path === '/api/local-auth/status') return json({ configured: true });
      return json({});
    });
    await page.goto('http://mc.smoke.test');
    await deskLoaded(page);
    await page.waitForFunction(() => window.DeskV1Engines && window.DeskV1Store);
    await page.evaluate(async () => {
      document.body.innerHTML = '<span id="refresh-timer" hidden></span><div style="width:100%;height:100vh;overflow:auto"><ol id="scene-root" style="max-width:640px"><li class="desk-v1-sb-scene" data-scene-id="s1">Scene one</li><li class="desk-v1-sb-scene" data-scene-id="s2">Scene two</li></ol><div id="panel" style="max-width:640px;padding:12px"></div></div>';
      window.owner = { kind: 'studio', id: 'smoke' };
      window.detail = {};
      await window.DeskV1Store.storyboard.load(window.owner, window.detail);
      window.DeskV1Engines.mountVideoRender(document.getElementById('panel'), {
        owner: window.owner, projectId: 'p1', sceneRoot: document.getElementById('scene-root'),
      });
    });
    const ask = page.locator('[data-suggest-ask]');
    const status = page.locator('[data-suggest-status]');
    const cards = page.locator('[data-suggest-card]');
    const tick = id => page.locator(`[data-scene-id="${id}"] [data-scene-render-select]`);
    const ready = () => page.waitForSelector('[data-suggest-card]');
    const staleShown = () => page.waitForSelector('[data-suggest-stale]');
    const noOldPrice = async () => !(await page.locator('[data-suggest-result]').textContent()).match(/credits/)
      && await cards.count() === 0 && await page.locator('[data-suggest-pick]').count() === 0;

    await ask.waitFor();
    check(await ask.isDisabled() && (await status.textContent()).includes('Tick Select'), `${width}: with no scene ticked the button is off and says why`);
    check(await status.getAttribute('aria-live') === 'polite' && await status.getAttribute('role') === 'status', `${width}: the status is announced to screen readers`);
    check(await page.evaluate(() => !!(document.querySelector('[data-suggest]').compareDocumentPosition(document.querySelector('[data-eng-model]')) & Node.DOCUMENT_POSITION_FOLLOWING)), `${width}: suggestions sit above the model picker`);
    await tick('s1').check();
    await tick('s2').check();
    check(await ask.isEnabled() && asked.length === 0 && priced.length === 0, `${width}: ticking scenes asks nothing by itself`);
    const before = await page.locator('[data-eng-model]').inputValue();
    await ask.focus();
    await page.keyboard.press('Enter');
    await ready();
    check(asked.length === 1 && priced.length === 3, `${width}: one press: one shortlist, one price check per model (${asked.length}/${priced.length})`);
    check(asked[0].scene_ids.join() === 's1,s2' && !('scenes' in asked[0]), `${width}: it sends which scenes, never their text`);
    check(await cards.count() === 3 && (await status.textContent()) === '3 suggestions ready.', `${width}: three cards, announced`);
    check(await ask.isEnabled(), `${width}: and can be asked again (opacity ${await ask.evaluate(el => getComputedStyle(el).opacity + ' ' + getComputedStyle(el).color)})`);
    check((await cards.nth(1).textContent()).includes('3 credits'), `${width}: each card shows its price`);
    check(await page.locator('[data-eng-model]').inputValue() === before, `${width}: nothing switches by itself`);
    check(await page.evaluate(() => !window.pwned && !document.querySelector('[data-suggest] img')), `${width}: a vendor name with markup is shown as text`);
    if (shots) await page.screenshot({ path: join(shots, `mc1304-suggestions-${width}.png`) });

    await cards.nth(1).locator('[data-suggest-pick]').focus();
    await page.keyboard.press('Enter');
    check(await page.locator('[data-eng-model]').inputValue() === 'cheap', `${width}: one tap picks the model`);
    check(await cards.nth(1).locator('[data-suggest-pick]').getAttribute('aria-pressed') === 'true', `${width}: the picked card says so`);
    check(await page.evaluate(() => document.activeElement?.dataset.suggestPick === 'cheap'), `${width}: keyboard focus stays on it`);
    await page.waitForFunction(() => document.querySelector('[data-eng-usd]')?.textContent.includes('40'));
    check(await cards.count() === 3 && !await page.locator('[data-suggest-stale]').count(), `${width}: picking a model does not date the suggestions`);

    await page.evaluate(() => {
      window.detail.scenes[0].line = 'A woman runs instead.';
      return window.DeskV1Store.storyboard.save(window.owner, window.detail);
    });
    await staleShown();
    check(await noOldPrice(), `${width}: a changed scene takes the old prices and pick buttons away`);
    check((await status.textContent()).includes('out of date'), `${width}: and says so`);
    if (shots) await page.screenshot({ path: join(shots, `mc1304-outdated-${width}.png`) });

    await ask.click(); await ready();
    await tick('s2').uncheck();
    await staleShown();
    check(await noOldPrice(), `${width}: unticking a scene dates the suggestions`);

    await ask.click(); await ready();
    await page.selectOption('[data-eng-ratio]', '9:16');
    await staleShown();
    check(await noOldPrice(), `${width}: a changed shape dates the suggestions`);

    let release; gate = new Promise(r => { release = r; });
    const seen = priced.length;
    await ask.click();
    await page.waitForFunction(() => document.querySelector('[data-suggest-status]').textContent.startsWith('Asking the price'));
    await tick('s2').check();
    // No old answer to mark here, so only the status line says it. Waiting on the
    // card marker ran into its 30s limit, and the page's own refresh then hit the wiped body.
    await page.waitForFunction(() => document.querySelector('[data-suggest-status]').textContent.includes('out of date'));
    release(); gate = null;
    await page.waitForTimeout(400);
    check(priced.length === seen + 1, `${width}: a change while pricing stops further price checks (${priced.length - seen})`);
    check(await cards.count() === 0 && await ask.isEnabled(), `${width}: the late answer is not shown`);

    fail = true;
    await ask.click();
    await page.waitForFunction(() => document.querySelector('[data-suggest-status]').textContent.startsWith('No suggestion'));
    check((await status.textContent()).includes('Higgsfield did not answer'), `${width}: a vendor failure is said plainly`);
    await page.selectOption('[data-eng-model]', 'other');
    await page.waitForFunction(() => document.querySelector('[data-eng-usd]')?.textContent.includes('40'));
    check(await page.locator('[data-eng-render-btn]').isEnabled(), `${width}: the normal picker still works`);

    check(renders.length === 0, `${width}: nothing was rendered`);
    check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${width}: no sideways scroll`);
    if (width === 390) check((await ask.boundingBox()).height >= 44, `${width}: the button is a full touch target`);
    check(errors.length === 0, `${width}: zero page errors (${errors.join('; ')})`);
    await context.close();
  }
} finally {
  await browser.close();
}
process.exitCode = failed ? 1 : 0;
