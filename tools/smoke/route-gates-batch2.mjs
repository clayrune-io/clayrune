#!/usr/bin/env node
// MC-1195: exercise the real rule editors and project archive picker.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const ROOT = fileURLToPath(new URL('../../', import.meta.url));
const ORIGIN = 'http://localhost:5199';
const PASSCODE = 'smoke-dashboard-passcode';
const ARCHIVE = '/fixture/backups/project.crbackup';
const OUTSIDE = '/fixture/downloads/project.crbackup';
const fixtures = loadStaticJsCss(ROOT, { lazyDesk: true });
fixtures['/'] = ['text/html', readFileSync(new URL('../../static/index.html', import.meta.url), 'utf8')];

const writes = [];
const previews = [];
const errors = [];
const browser = await chromium.launch();
try {
  const page = await browser.newPage();
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', route => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== ORIGIN) return route.abort();
    const path = url.pathname;
    const method = req.method();
    const json = (body, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    const asset = fixtures[path];
    if (asset) return route.fulfill({ status: 200, contentType: asset[0], body: asset[1] });
    if (path === '/api/config') return json({ setup_completed: true, default_provider: 'claude' });
    if (path === '/api/projects') return json([{ id: 'gates', name: 'Gate smoke', status: 'active', project_path: '/fixture/project' }]);
    if (path === '/api/local-auth/status') return json({ configured: true });
    if (path === '/api/rules/shared' || path === '/api/project/gates/rules') {
      if (method === 'GET') return json({ agent_rules: '', shared_rules: '' });
      const body = req.postDataJSON();
      if (body.passcode !== PASSCODE) return json({ error: 'bad_passcode' }, 403);
      writes.push({ path, body });
      return json({ ok: true });
    }
    if (path === '/api/backup/list') return json({ backups: [] });
    if (path === '/api/backup/import') {
      const body = req.postDataJSON();
      if (!body.apply) {
        previews.push(body);
        if (body.path !== ARCHIVE) return json({
          error: 'archive_path_not_allowed',
          message: 'Choose an archive in the Clayrune uploads or backup folder.',
        }, 400);
        return json({ announcement: 'Archive ready to import', collisions: {}, contains_secrets: false });
      }
      if (body.passcode !== PASSCODE) return json({ error: 'bad_passcode' }, 403);
      writes.push({ path, body });
      return json({ status: 'skipped', reason: 'Test import completed' });
    }
    return route.abort();
  });
  const proof = page.locator('[data-modal-id^="__human-proof-"]');
  async function confirm() {
    await proof.locator('input[id^="hp-passcode-"]').fill(PASSCODE);
    await proof.getByRole('button', { name: 'Confirm', exact: true }).click();
    await proof.waitFor({ state: 'detached' });
  }
  async function save(field, savedId, text, path, key) {
    await page.locator(field).fill(text);
    const action = page.locator(field + ' + div .btn-save-rules');
    const before = writes.length;
    await action.click();
    await proof.waitFor();
    assert.equal(writes.length, before, 'save waits for dashboard confirmation');
    assert.equal(await page.locator(savedId).evaluate(el => el.classList.contains('show')), false);
    await confirm();
    assert.deepEqual(writes.at(-1), { path, body: { [key]: text, passcode: PASSCODE } });
    await page.locator(savedId + '.show').waitFor();
  }

  await page.goto(ORIGIN, { waitUntil: 'domcontentloaded' });
  await page.getByText('Gate smoke', { exact: true }).first().waitFor({ state: 'attached' });
  await page.evaluate(() => window.openRulesModal('gates'));
  await save('#rules-agent-gates', '#rules-saved-agent-gates', 'project fixture', '/api/project/gates/rules', 'agent_rules');
  await save('#rules-shared-gates', '#rules-saved-shared-gates', 'project editor fixture', '/api/rules/shared', 'shared_rules');
  await page.evaluate(() => window.closeModalById('__rules_gates'));
  await page.evaluate(() => window.openSharedRulesEditor());
  await save('#shared-rules-global', '#shared-rules-global-saved', 'sidebar fixture', '/api/rules/shared', 'shared_rules');

  const beforeCancel = writes.length;
  await page.locator('#shared-rules-global').locator('..').getByRole('button', { name: 'Save', exact: true }).click();
  await proof.getByRole('button', { name: 'Cancel', exact: true }).click();
  await proof.waitFor({ state: 'detached' });
  assert.equal(writes.length, beforeCancel, 'cancel sends no mutation');

  await page.evaluate(() => window.openBackupSurface('import'));
  await page.getByText('Use an archive in the Clayrune uploads or backup folder.').waitFor();
  const preview = page.locator('#backup-import-preview');
  const archiveField = page.getByLabel('Archive path (.crbackup)');
  assert.equal(await preview.isDisabled(), true);
  await archiveField.fill(OUTSIDE);
  await preview.click();
  await page.getByText('Choose an archive in the Clayrune uploads or backup folder.').waitFor();
  await archiveField.fill(ARCHIVE);
  await preview.click();
  await page.getByText('Archive ready to import').waitFor();
  assert.deepEqual(previews, [{ path: OUTSIDE }, { path: ARCHIVE }]);
  await page.locator('[data-modal-id="__backup"]').getByRole('button', { name: 'Import', exact: true }).click();
  await confirm();
  await page.getByText('Test import completed').waitFor();
  assert.equal(writes.at(-1).body.apply, true);
  assert.equal(writes.at(-1).body.passcode, PASSCODE);
  assert.deepEqual(errors, []);
  console.log('PASS rule saves in both editors, cancel, archive path guidance, preview and passcode-confirmed apply');
} finally {
  await browser.close();
}
