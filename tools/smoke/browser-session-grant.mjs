import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = resolve(import.meta.dirname, '../..');
const files = loadStaticJsCss(root);
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const profilePath = '/api/browser/profiles/main/session-grants';
const chat = { agent_session_id: 'manual-one', name: 'Dave', project_id: 'mc', incognito: true };
const project = {
  id: 'mc', name: 'Fixture project', status: 'active', domain: 'general', project_path: '/smoke',
  activity_log: [], backlog: [], display_order: 0,
};
const addresses = ['192.168.86.1', 'fd12:3456::1'];
const browser = await chromium.launch({ headless: true });

try {
  for (const width of [1280, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 844 } });
    const requests = [];
    const grant = { ...chat, profile: 'main', hosts: addresses, expires_at: Date.now() / 1000 + 1000 };
    let grants = [];
    await page.route('**/*', route => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      const json = body => route.fulfill({ json: body });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (path === '/api/projects') return json([project]);
      if (path === '/api/local-auth/status') return json({ configured: true, authed: true });
      if (path === '/api/update-ping/status') return json({ disclosed: true });
      if (path === '/api/project/mc/browser/status') {
        return json({ sessions: [{
          session_id: 'pane-one', status: 'running', profile: 'main', url: 'about:blank',
        }] });
      }
      if (path === '/api/browser/profiles') return json({ profiles: [{ name: 'main', in_use_by: 'pane-one' }] });
      if (path === '/api/browser/agent-read') return json({ profiles: {}, unattended_operate_enabled: false });
      if (path === '/api/browser/stream') return route.fulfill({ contentType: 'text/event-stream', body: ': ping\n\n' });
      if (path === profilePath + '/list' && req.method() === 'POST') {
        requests.push({ action: 'list', body: req.postDataJSON() });
        return json({ chats: [chat], grants });
      }
      if (path === profilePath && req.method() === 'POST') {
        requests.push({ action: 'allow', body: req.postDataJSON() });
        grants = [grant];
        return json({ ok: true, grant });
      }
      if (path === profilePath + '/manual-one' && req.method() === 'DELETE') {
        requests.push({ action: 'revoke', body: req.postDataJSON() });
        grants = [];
        return json({ ok: true });
      }
      return path.startsWith('/api/') ? json({}) : route.abort();
    });

    await page.goto('http://mc.smoke.test', { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => typeof window.openBrowserPane === 'function' &&
      typeof window.bpSessionGrantEdit === 'function' && typeof window.humanProofFetch === 'function');
    await page.waitForFunction(() => allProjects.some(project => project.id === 'mc'));
    await page.evaluate(() => {
      openProjectModal('mc');
      return window.openBrowserPane(null, 'mc', 'pane-one');
    });
    if (width < 960) {
      await page.locator('#mc-browser-pane [data-bp="menu"]').click();
      await page.locator('#mc-browser-pane [data-bp="mm-profile"]').click();
    } else {
      await page.locator('#mc-browser-pane [data-bp="sessions"]').click();
    }
    await page.getByRole('button', { name: 'Allow a chat', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Allow a chat' });
    const proof = page.locator('[data-modal-id^="__human-proof-"]');
    async function confirmProof(message, expectedCount) {
      await proof.waitFor({ state: 'visible' });
      assert.equal(requests.length, expectedCount);
      assert.match(await proof.innerText(), message);
      await proof.locator('input[id^="hp-passcode-"]').fill('test-passcode');
      await proof.getByRole('button', { name: 'Confirm', exact: true }).click();
    }
    assert.equal(await dialog.isVisible(), false);
    await confirmProof(/View manual chats and live grants/, 0);
    await dialog.getByLabel('Manual chat').selectOption({ label: 'Dave (Incognito) · mc · manual-one' });
    await dialog.getByLabel('IP addresses, separated by commas').fill(addresses.join(', '));
    await dialog.getByRole('button', { name: 'Allow', exact: true }).click();

    await confirmProof(/192\.168\.86\.1.*fd12:3456::1.*main/, 1);
    await dialog.getByText('Chat access granted.').waitFor();
    assert.deepEqual(requests, [
      { action: 'list', body: { passcode: 'test-passcode' } },
      { action: 'allow', body: { agent_session_id: 'manual-one', hosts: addresses, passcode: 'test-passcode' } },
    ]);
    assert.match(await dialog.getByRole('list', { name: 'Live grants' }).innerText(), /Dave.*192\.168\.86\.1/);
    await dialog.getByRole('button', { name: /^Revoke access for Dave \(Incognito\)/ }).click();
    await confirmProof(/Revoke access for Dave/, 2);
    await dialog.getByText('Access revoked.').waitFor();
    assert.equal(await dialog.getByRole('listitem').count(), 0);
    assert.deepEqual(requests[2], { action: 'revoke', body: { passcode: 'test-passcode' } });
    assert.equal(await proof.count(), 0);
    await page.close();
    console.log(`PASS browser session grant (${width}px): profile control, passcode, grant list and revoke`);
  }
} finally {
  await browser.close();
}
