#!/usr/bin/env node
/** New-project form: the "Main agent" picker. Hermetic: real SPA + real create
 * handler, every request fulfilled by Playwright, no server.
 * Run: node tools/smoke/new-project-main-agent.mjs
 *
 * Pins: numbered inputs top-down with only Create using btn-add; Claydo
 * preselected when the roster has it; the create body carries the choice
 * ('' when "None"); an unloadable roster omits the key so the server default
 * applies; the project profile dialog (shares the option builder) still lists
 * the roster with its current value selected.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const HTML = readFileSync(resolve(ROOT, 'static/index.html'), 'utf8');
const STATIC = loadStaticJsCss(ROOT);
const BASE = JSON.parse(readFileSync(resolve(ROOT, 'tools/smoke/fixtures/projects.json'), 'utf8'))[0];
const ORIGIN = 'http://mc.smoke.test';
const CLAYDO = { name: 'claydo', scope: 'global', display_name: 'claydo', agent_name: 'Claydo' };
const BUILDER = { name: 'builder', scope: 'global', display_name: 'builder', agent_name: 'Tobin' };
const browser = await chromium.launch();

async function scenario(label, roster, run) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  page.setDefaultTimeout(6000);
  const errors = [], creates = [];
  const projects = [{ ...BASE, default_character: 'global:builder' }];
  page.on('pageerror', e => errors.push(e.message));
  page.on('dialog', d => d.dismiss());
  await page.addInitScript(() => localStorage.setItem('walkthrough_done', '1'));
  await page.route('**/*', route => {
    const req = route.request(), url = new URL(req.url()), path = url.pathname;
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (url.hostname === 'cdn.jsdelivr.net' && path.includes('/mermaid@')) return route.fulfill({
      status: 200, contentType: 'text/javascript', headers: { 'Access-Control-Allow-Origin': '*' },
      body: 'export default { initialize() {}, render: async () => ({ svg: "<svg></svg>" }) };',
    });
    if (path === '/') return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: HTML });
    if (STATIC[path]) return route.fulfill({ status: 200, contentType: STATIC[path][0], body: STATIC[path][1] });
    if (path === '/api/projects') return json(projects);
    if (path === '/api/config') return json({ setup_completed: true });
    if (path === '/api/characters') return roster ? json(roster) : route.abort();
    if (path === '/api/avatars') return json({ figures: [] });
    if (path === '/api/local-auth/status') return json({ configured: true });
    const m = path.match(/^\/api\/project\/([^/]+)$/);
    if (m && req.method() === 'POST') {
      const id = decodeURIComponent(m[1]);
      creates.push({ id, body: JSON.parse(req.postData()) });
      projects.push({ ...BASE, id, ...JSON.parse(req.postData()) });
      return json({ ok: true, id });
    }
    return route.abort();
  });
  await page.goto(ORIGIN, { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => typeof window.openNewProjectForm === 'function'
    && typeof allProjects !== 'undefined' && allProjects.length > 0);
  await page.evaluate(() => window.openNewProjectForm());
  await page.locator('#new-proj-main-agent').waitFor();
  await run({ page, creates, projects });
  assert.deepEqual(errors, [], `${label}: page errors`);
  console.log(`PASS ${label}`);
  await ctx.close();
}

const create = async (page, id) => {
  await page.locator('#new-proj-name').fill(id);
  await page.locator('#new-proj-id').fill(id);
  await page.locator('[data-modal-id="__new_project"] button[onclick="createProject()"]').click();
  await page.waitForFunction(() => !document.querySelector('[data-modal-id="__new_project"]'));
};
const optionValues = page => page.locator('#new-proj-main-agent option').evaluateAll(o => o.map(x => x.value));

try {
  await scenario('numbered inputs, only Create is the accent button', [CLAYDO, BUILDER], async ({ page }) => {
    const labels = await page.locator('[data-modal-id="__new_project"] .form-group > label')
      .evaluateAll(l => l.map(x => x.textContent.trim()));
    assert.deepEqual(labels, ['1. Name', '2. ID (slug)', '3. Domain', '4. Main agent', '5. Project Path (optional)']);
    const accent = await page.locator('[data-modal-id="__new_project"] .new-project-form button.btn-add')
      .evaluateAll(b => b.map(x => x.textContent.trim()));
    assert.deepEqual(accent, ['Create Project']);
  });

  await scenario('Claydo preselected and sent on create', [CLAYDO, BUILDER], async ({ page, creates }) => {
    await page.waitForFunction(() => !document.getElementById('new-proj-main-agent').disabled);
    assert.equal(await page.locator('#new-proj-main-agent').inputValue(), 'global:claydo');
    assert.deepEqual(await optionValues(page), ['', 'global:claydo', 'global:builder']);
    await create(page, 'claydo_proj');
    assert.equal(creates[0].body.default_character, 'global:claydo');
  });

  await scenario('another agent can be picked', [CLAYDO, BUILDER], async ({ page, creates }) => {
    await page.waitForFunction(() => !document.getElementById('new-proj-main-agent').disabled);
    await page.locator('#new-proj-main-agent').selectOption('global:builder');
    await create(page, 'builder_proj');
    assert.equal(creates[0].body.default_character, 'global:builder');
  });

  await scenario('None is sent as blank, not omitted', [CLAYDO, BUILDER], async ({ page, creates }) => {
    await page.waitForFunction(() => !document.getElementById('new-proj-main-agent').disabled);
    await page.locator('#new-proj-main-agent').selectOption('');
    await create(page, 'none_proj');
    assert.equal(creates[0].body.default_character, '');
  });

  await scenario('no Claydo in the roster: nothing preselected', [BUILDER], async ({ page }) => {
    await page.waitForFunction(() => !document.getElementById('new-proj-main-agent').disabled);
    assert.equal(await page.locator('#new-proj-main-agent').inputValue(), '');
  });

  await scenario('roster unavailable: picker disabled, key omitted', null, async ({ page, creates }) => {
    await page.waitForFunction(() => /Could not load/.test(document.getElementById('new-proj-main-agent').textContent));
    assert.equal(await page.locator('#new-proj-main-agent').isDisabled(), true);
    await create(page, 'offline_proj');
    assert.equal('default_character' in creates[0].body, false);
  });

  await scenario('profile dialog still lists the roster with the current value', [CLAYDO, BUILDER], async ({ page }) => {
    await page.evaluate(() => window.closeModalById('__new_project'));
    // The dialog reads the lazy roster cache and does not re-render when it lands,
    // so warm it first (existing behaviour, not part of this change).
    await page.evaluate(id => window._ensureCharacters(id), BASE.id);
    await page.waitForFunction(id => window.characterCacheFor(id).length === 2, BASE.id);
    await page.evaluate(id => window.openProjectProfileDialog(id), BASE.id);
    await page.waitForFunction(() => document.querySelectorAll('#pfd-character option').length === 3);
    assert.equal(await page.locator('#pfd-character').inputValue(), 'global:builder');
  });
} finally {
  await browser.close();
}
