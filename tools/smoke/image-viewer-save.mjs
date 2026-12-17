#!/usr/bin/env node
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { chromium } from 'playwright';
import { serveStaticFromDisk } from './_static-from-disk.mjs';

const path = 'C:/pictures/floor share #1.png';
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==', 'base64');
const filename = 'floor share #1.png';
const browser = await chromium.launch();

// Chromium fetches <a download> HTTP targets outside Playwright's page routes.
const server = createServer((req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1');
  if (url.pathname === '/') {
    res.writeHead(200, { 'content-type': 'text/html' });
    res.end('<!doctype html><link rel="stylesheet" href="/static/css/image-viewer.css">'
      + '<script type="module" src="/static/js/image-viewer.js"></script>');
  } else if (['/api/serve-image', '/api/serve-file'].includes(url.pathname) && url.searchParams.get('path') === path) {
    const disposition = url.searchParams.get('inline') === '0' ? 'attachment' : 'inline';
    res.writeHead(200, { 'content-type': 'image/png', 'content-disposition': `${disposition}; filename="${filename}"` });
    res.end(png);
  } else {
    res.writeHead(404).end();
  }
});

try {
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const origin = `http://127.0.0.1:${server.address().port}`;
  const imageUrl = `${origin}/api/serve-image?path=${encodeURIComponent(path)}`;
  const fileUrl = `${origin}/api/serve-file?path=${encodeURIComponent(path)}&inline=1`;
  const page = await browser.newPage({ acceptDownloads: true });
  await serveStaticFromDisk(page);
  await page.goto(origin);
  await page.waitForFunction(() => window._openImageViewer);

  const button = name => page.locator(`[data-iv="${name}"]`);
  const open = async src => {
    await page.evaluate(src => window._openImageViewer(src), src);
    await page.locator('.iv-image').waitFor({ state: 'visible' });
  };
  const save = async () => {
    const [download] = await Promise.all([page.waitForEvent('download'), button('save').click()]);
    assert.equal(download.suggestedFilename(), filename);
    assert.deepEqual(await readFile(await download.path()), png);
    return download.url();
  };

  await open(imageUrl);
  assert.equal(await save(), imageUrl);
  console.log('PASS served image downloads from its original HTTP URL');
  await button('rotate').click();
  assert.equal(await page.locator('.image-viewer').getAttribute('data-rotation'), '90');
  assert.ok((await save()).startsWith(`blob:${origin}/`));
  console.log('PASS rotated browser view saves the original bytes through a blob');
  await button('close').click();

  await open(fileUrl);
  const attachment = new URL(await save());
  assert.equal(attachment.origin, origin);
  assert.equal(attachment.pathname, '/api/serve-file');
  assert.equal(attachment.searchParams.get('path'), path);
  assert.equal(attachment.searchParams.get('inline'), '0');
  console.log('PASS served file switches from inline display to attachment');
  await button('close').click();

  await page.evaluate(() => {
    window.__clayruneAPK = { download: true };
    window.nativeDownloads = [];
    window.ClayruneNativeHttp = { download: href => window.nativeDownloads.push(href) };
  });
  await open(imageUrl);
  await button('save').click();
  assert.deepEqual(await page.evaluate(() => window.nativeDownloads), [imageUrl]);
  await button('rotate').click();
  await button('save').click();
  assert.match(await page.locator('.iv-notice').textContent(), /Rotate back to the original orientation/);
  for (let i = 0; i < 3; i++) await button('rotate').click();
  await button('save').click();
  assert.deepEqual(await page.evaluate(() => window.nativeDownloads), [imageUrl, imageUrl]);
  assert.equal(await page.locator('.iv-notice').count(), 0);
  console.log('PASS Android bridge saves the served image and explains how to retry after rotation');
  await button('close').click();

  await open(`data:image/png;base64,${png.toString('base64')}`);
  await button('save').click();
  assert.match(await page.locator('.iv-notice').textContent(), /in a browser to save it/);
  assert.deepEqual(await page.evaluate(() => window.nativeDownloads), [imageUrl, imageUrl]);
  console.log('PASS Android explains the browser fallback for an embedded image');
} finally {
  server.close();
  await browser.close();
}
