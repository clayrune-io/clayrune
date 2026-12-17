import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const html = readFileSync(new URL('../../static/index.html', import.meta.url), 'utf8');
const assets = loadStaticJsCss(root);
const surveyPath = '/api/worktrees/preserved?summary=1';
const browser = await chromium.launch();
try {
  for (const width of [390, 1280]) {
    const page = await browser.newPage({ viewport: { width, height: 850 } });
    let surveys = 0;
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.host !== 'feed.smoke.test') return route.abort();
      if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: html });
      const asset = assets[url.pathname];
      if (asset) return route.fulfill({ contentType: asset[0], body: asset[1] });
      if (url.pathname === '/api/config') return route.fulfill({ json: {} });
      if (url.pathname === '/api/projects') return route.fulfill({ json: [
        { id: 'sample', name: 'Sample', status: 'active', domain: 'general', backlog_total_count: 0 },
      ] });
      if (url.pathname + url.search === surveyPath) {
        surveys++;
        return route.fulfill({ json: { totals: { preserved: 1 } } });
      }
      return route.abort();
    });
    await page.goto('http://feed.smoke.test/', { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    assert.equal(await page.locator('#feed-col').isVisible(), false);
    assert.equal(surveys, 0, `${width}px boot: hidden feed requested a worktree survey`);

    const survey = page.waitForResponse(response => response.url().endsWith(surveyPath));
    await page.evaluate(() => {
      document.getElementById('feed-col').style.setProperty('display', 'flex', 'important');
      window.renderFeed();
    });
    assert.equal((await survey).ok(), true);
    assert.equal(surveys, 1);
    await page.close();
    console.log(`PASS ${width}px: hidden feed skips the survey, visible feed still loads it`);
  }
} finally {
  await browser.close();
}
