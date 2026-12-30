#!/usr/bin/env node
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import { resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const staticRoot = fileURLToPath(new URL('../../static/', import.meta.url));
const origin = 'http://mc.smoke.test';
const project = { id: 'connector-smoke', name: 'Connector smoke', project_path: '/connector-smoke' };
const endpoint = `/api/project/${project.id}`;
const browser = await chromium.launch();
try {
  for (const width of [1440, 412]) {
    const context = await browser.newContext({ viewport: { width, height: 915 } });
    try {
      const page = await context.newPage();
      await page.addInitScript(() => localStorage.setItem('walkthrough_done', '1'));
      const errors = [];
      const writes = [];
      let enabled = true;
      page.on('pageerror', error => errors.push(error.message));
      await page.route('**/*', (route) => {
        const req = route.request();
        const path = new URL(req.url()).pathname;
        const json = (body) => route.fulfill({ json: body });
        if (path === '/') {
          return route.fulfill({ contentType: 'text/html', body: readFileSync(resolve(staticRoot, 'index.html')) });
        }
        if (path.startsWith('/static/')) {
          const file = resolve(staticRoot, path.slice('/static/'.length));
          return file.startsWith(resolve(staticRoot) + sep) && existsSync(file)
            ? route.fulfill({ path: file }) : route.abort();
        }
        if (path === '/api/projects') return json([project]);
        if (path === '/api/floor') return json({ rooms: [], quiet: [], bench: [], counts: {} });
        if (path === '/api/mcp') return json([]);
        if (path === endpoint + '/connectors') {
          return json({ catalogue_state: 'ready', connectors: [
            { name: 'claude.ai Fixture Drive', source: 'claude_account', state: 'connected',
              enabled, configurable: true },
            { name: 'claude.ai Fixture Calendar', source: 'claude_account', state: 'needs_sign_in',
              enabled: true, configurable: true },
          ] });
        }
        if (path === endpoint + '/claude-account-connectors' && req.method() === 'PUT') {
          const body = req.postDataJSON();
          writes.push(body);
          enabled = body.enabled;
          return json(body);
        }
        return path.startsWith('/api/') ? json({}) : route.abort();
      });

      await page.goto(origin + '/', { waitUntil: 'domcontentloaded' });
      await page.waitForFunction(() => typeof window.openAllMCPForProject === 'function');
      await page.evaluate(id => window.openAllMCPForProject(id), project.id);
      const group = page.getByRole('region', { name: 'From your Claude account' });
      const drive = group.getByRole('switch', { name: 'Fixture Drive' });
      await drive.waitFor();
      assert(await drive.isChecked(), 'Drive should default to on');
      assert(await group.getByText('Connected', { exact: true }).isVisible());
      assert(await group.getByText('Needs sign-in', { exact: true }).isVisible());
      assert(await group.getByText('Manage connections in Claude’s connector settings.').isVisible());
      assert.equal(await group.getByRole('button', { name: /Edit|Delete/ }).count(), 0);
      const bounds = await group.boundingBox();
      assert(bounds && bounds.x >= 0 && bounds.x + bounds.width <= width, 'connector group fits viewport');
      const off = page.waitForResponse(response => response.url().endsWith('/claude-account-connectors'));
      await drive.uncheck();
      assert((await off).ok());
      assert.deepEqual(writes, [{ name: 'claude.ai Fixture Drive', enabled: false }]);
      assert.equal(await drive.isChecked(), false);
      assert.deepEqual(errors, []);
      console.log(`PASS ${width}px: account connector states, controls, save and layout`);
    } finally {
      await context.close();
    }
  }
} finally {
  await browser.close();
}
