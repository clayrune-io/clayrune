#!/usr/bin/env node
// Attaching files to a Desk agent message: the paperclip (file chooser), a pasted
// picture and a dropped file each show a removable chip, an unsupported type is
// refused in plain words, Send waits for the upload, and the request body names the
// saved files. The sent turn shows them in the thread and still does after a reload.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { workspaceFromFixtures } from './desk-v1-fixture-api.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const chatPath = '/api/desk/projects/clayrune/chat';
const characters = [{ scope: 'global', name: 'claydo', agent_name: 'Claydo', avatar: 'fig:claydo' }];
// 1x1 transparent PNG.
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAHYxuKQAAAABJRU5ErkJggg==', 'base64');
const bar = '.desk-v1-agent-bar';

async function check(width, height) {
  const context = await chromium.launchPersistentContext('', {
    viewport: { width, height }, isMobile: width === 390, hasTouch: width === 390,
  });
  try {
    const page = context.pages()[0];
    const workspace = workspaceFromFixtures();
    const project = workspace.projects[0];
    const thread = [{ id: 'initial', role: 'agent', agent: 'Claydo', text: 'I can help plan your next campaign.', place: { surface: 'home', campaign_id: null, piece_id: null } }];
    const posts = [], uploads = [], errors = [];
    let uploadMode = 'ok';   // ok | slow | fail
    let saved = 0;
    page.on('pageerror', (error) => errors.push(error.message));
    await page.route('**/*', async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const path = url.pathname;
      const json = (body, status = 200) => route.fulfill({ json: body, status });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
      const avatar = path.match(/^\/api\/avatars\/(claydo|guard)$/)?.[1];
      if (avatar || path === '/assets/claydo-idle.webp') {
        const asset = avatar ? `assets/avatars/${avatar}.webp` : 'assets/claydo-idle.webp';
        return route.fulfill({ contentType: 'image/webp', body: readFileSync(resolve(root, asset)) });
      }
      if (path === '/api/config') return json({ desk_v1_live: true });
      if (path === '/api/characters') return json(characters);
      if (path === '/api/projects') return json(workspace.projects.map((row) => ({ ...row, status: 'active', activity_log: [], backlog: [] })));
      if (path === '/api/desk/workspace') return json(workspace);
      if (path === '/api/agent/upload-image') {
        assert.equal(request.method(), 'POST');
        const body = request.postData() || '';
        const name = /filename="([^"]+)"/.exec(body)?.[1] || 'file';
        uploads.push(name);
        if (uploadMode === 'slow') await new Promise((resume) => setTimeout(resume, 700));
        if (uploadMode === 'fail') return json({ error: 'file too large' }, 413);
        const ext = /\.[A-Za-z0-9]+$/.exec(name)?.[0] || '.png';
        return json({ ok: true, path: `/uploads/agent_${String(++saved).padStart(10, '0')}${ext}` });
      }
      if (path === '/api/serve-image') return route.fulfill({ contentType: 'image/png', body: PNG });
      if (path === chatPath || path === `${chatPath}/read`) {
        const agent = { ref: project.presence.desk_agent, name: 'Claydo' };
        if (path.endsWith('/read')) return json({ agent, thread });
        const body = request.postDataJSON();
        posts.push(body);
        const turns = [
          { id: `user-${posts.length}`, role: 'user', text: body.message, place: body.place,
            ...(body.attachments ? { attachments: body.attachments.map((a) => ({ name: a.name, path: a.path,
              kind: /\.(png|jpe?g|gif|webp)$/i.test(a.name) ? 'image' : 'text' })) } : {}) },
          { id: `agent-${posts.length}`, role: 'agent', agent: 'Claydo', text: `Reply ${posts.length}.`, place: body.place },
        ];
        thread.push(...turns);
        return json({ agent, turns });
      }
      if (path === '/api/desk/library/folders') return json({ folders: [] });
      if (path.startsWith('/api/desk/') && request.method() === 'GET') return json({ thread: [], library: [] });
      return route.abort();
    });

    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    const row = page.locator(bar);
    const latest = row.locator('[data-bar-latest]');
    const form = row.locator('form');
    const input = form.getByRole('textbox');
    const send = form.locator('[data-bar-send]');
    const clip = form.locator('[data-attach-button]');
    const chips = row.locator('[data-attach-chips] [data-attach-chip]');
    await row.locator('[data-bar-project]').selectOption('clayrune');
    await latest.filter({ hasText: 'I can help plan your next campaign.' }).waitFor();

    // The same transfers a browser makes for a paste and a drop.
    const transfer = (target, kind, name, type, bytes) => page.evaluate(([sel, how, fileName, mime, data]) => {
      const dt = new DataTransfer();
      dt.items.add(new File([Uint8Array.from(atob(data), (c) => c.charCodeAt(0))], fileName, { type: mime }));
      const node = document.querySelector(sel);
      const make = (type, init) => (how === 'paste' ? new ClipboardEvent(type, { ...init, clipboardData: dt })
        : new DragEvent(type, { ...init, dataTransfer: dt }));
      if (how === 'drop') node.dispatchEvent(make('dragover', { bubbles: true, cancelable: true }));
      return node.dispatchEvent(make(how, { bubbles: true, cancelable: true }));
    }, [target, kind, name, type, bytes.toString('base64')]);
    const toasts = page.locator('#toast-container');

    assert.equal(await clip.isVisible(), true, 'a paperclip button is in the composer');
    assert.ok((await clip.boundingBox()).height >= (width === 390 ? 43 : 20), 'a finger-sized target on a phone');

    // 1. Paperclip: the browser's file chooser.
    const [chooser] = await Promise.all([page.waitForEvent('filechooser'), clip.click()]);
    await chooser.setFiles({ name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from('launch notes') });
    await chips.filter({ hasText: 'notes.txt' }).waitFor();
    await row.locator('[data-attach-chip="notes.txt"][data-status="ready"]').waitFor();

    // 2. A type that is refused says so and adds nothing.
    await form.locator('[data-attach-picker]').setInputFiles({ name: 'report.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF') });
    await toasts.filter({ hasText: '"report.pdf" cannot be attached' }).waitFor();
    assert.match(await toasts.innerText(), /text files \(txt, md, csv, json, code\)/);
    assert.equal(await chips.count(), 1);

    // 3. Paste a picture into the field.
    await input.focus();
    assert.equal(await transfer(`${bar} form [data-bar-message]`, 'paste', 'image.png', 'image/png', PNG), false, 'the paste was taken');
    await row.locator('[data-attach-chip="image.png"][data-status="ready"]').waitFor();
    assert.equal(await row.locator('[data-attach-chip="image.png"] img').count(), 1, 'a picture shows a thumbnail');

    // 4. Drop a file on the composer.
    await transfer(`${bar} form`, 'drop', 'data.csv', 'text/csv', Buffer.from('a,b\n1,2'));
    await row.locator('[data-attach-chip="data.csv"][data-status="ready"]').waitFor();
    assert.equal(await chips.count(), 3);

    const shot = (name) => process.env.MC_DESK_ATTACH_SHOTS && page.screenshot({ path: resolve(process.env.MC_DESK_ATTACH_SHOTS, `attach-${name}-${width}.png`), animations: 'disabled' });
    await shot('bar');
    // 5. A chip can be removed.
    await row.locator('[data-attach-chip="data.csv"] button').click();
    assert.equal(await chips.count(), 2);

    // 6. Send waits for an upload still running.
    uploadMode = 'slow';
    await transfer(`${bar} form`, 'drop', 'slow.md', 'text/markdown', Buffer.from('# hi'));
    await row.locator('[data-attach-chip="slow.md"][data-status="uploading"]').waitFor();
    await input.fill('Look at these');
    assert.equal(await send.isDisabled(), true, 'Send is off while a file uploads');
    await row.locator('[data-attach-chip="slow.md"][data-status="ready"]').waitFor();
    assert.equal(await send.isDisabled(), false);

    // 7. A failed upload keeps its chip and blocks Send until it is removed.
    uploadMode = 'fail';
    await transfer(`${bar} form`, 'drop', 'big.json', 'application/json', Buffer.from('{}'));
    const failed = row.locator('[data-attach-chip="big.json"][data-status="failed"]');
    await failed.waitFor();
    assert.match(await failed.innerText(), /Upload failed: file too large/);
    assert.equal(await send.isDisabled(), true);
    await failed.locator('button').click();
    assert.equal(await send.isDisabled(), false);
    uploadMode = 'ok';

    // 8. Send: the request carries the saved files, the chips clear, the turn shows them.
    await send.click();
    await latest.filter({ hasText: 'Reply 1.' }).waitFor();
    assert.equal(posts.length, 1);
    assert.deepEqual(posts[0].attachments.map((a) => a.name), ['notes.txt', 'image.png', 'slow.md']);
    assert.ok(posts[0].attachments.every((a) => /^\/uploads\/agent_\d{10}\.\w+$/.test(a.path)), JSON.stringify(posts[0].attachments));
    assert.equal(posts[0].message, 'Look at these');
    assert.equal(await chips.count(), 0, 'the chips clear after a send');

    // 9. The chat window: the thread shows the files; its own paperclip and drop zone work.
    await latest.click();
    const win = page.locator('.desk-v1-agent-window');
    await win.waitFor();
    const sent = win.locator('[data-attach-sent]');
    await sent.waitFor();
    assert.equal(await sent.locator('[data-attach-chip]').count(), 3);
    assert.equal(await sent.locator('img').count(), 1);
    assert.match(await sent.locator('img').getAttribute('src'), /^\/api\/serve-image\?path=/);
    const winClip = win.locator('[data-attach-button]');
    const [chooser2] = await Promise.all([page.waitForEvent('filechooser'), winClip.click()]);
    await chooser2.setFiles({ name: 'second.py', mimeType: 'text/x-python', buffer: Buffer.from('print(1)') });
    await win.locator('[data-attach-chips] [data-attach-chip="second.py"][data-status="ready"]').waitFor();
    await transfer('.desk-v1-agent-window-content', 'drop', 'shot.png', 'image/png', PNG);
    await win.locator('[data-attach-chips] [data-attach-chip="shot.png"][data-status="ready"]').waitFor();
    await win.locator('textarea').fill('And these two');
    await shot('window');
    await win.locator('[data-chat-send]').click();
    await win.locator('p', { hasText: 'Reply 2.' }).waitFor();
    assert.deepEqual(posts[1].attachments.map((a) => a.name), ['second.py', 'shot.png']);

    // 10. A reload reads the turns back from the server and still shows the files.
    await page.reload({ waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    await row.locator('[data-bar-project]').selectOption('clayrune');
    await row.locator('[data-bar-latest]').filter({ hasText: 'Reply 2.' }).waitFor();
    await row.locator('[data-bar-latest]').click();
    const after = page.locator('.desk-v1-agent-window [data-attach-sent]');
    await after.first().waitFor();
    assert.equal(await after.count(), 2);
    assert.deepEqual(await after.first().locator('[data-attach-chip]').evaluateAll((n) => n.map((x) => x.dataset.attachChip)), ['notes.txt', 'image.png', 'slow.md']);

    // 11. A file alone sends: Send is off with nothing, on once a file is ready, and the turn is only chips.
    const winSend = page.locator('.desk-v1-agent-window [data-chat-send]');
    assert.equal(await winSend.isDisabled(), true, 'no text and no file: Send is off');
    const [chooser3] = await Promise.all([page.waitForEvent('filechooser'), page.locator('.desk-v1-agent-window [data-attach-button]').click()]);
    await chooser3.setFiles({ name: 'alone.md', mimeType: 'text/markdown', buffer: Buffer.from('# alone') });
    await page.locator('.desk-v1-agent-window [data-attach-chips] [data-attach-chip="alone.md"][data-status="ready"]').waitFor();
    assert.equal(await page.locator('.desk-v1-agent-window textarea').inputValue(), '');
    assert.equal(await winSend.isDisabled(), false, 'a ready file is enough to send');
    await winSend.click();
    await page.locator('.desk-v1-agent-window p', { hasText: 'Reply 3.' }).waitFor();
    assert.equal(posts.length, 3);
    assert.equal(posts[2].message, '');
    assert.deepEqual(posts[2].attachments.map((a) => a.name), ['alone.md']);
    const mine = page.locator('.desk-v1-agent-window p[data-role="user"]').last();
    assert.equal((await mine.innerText()).replace(/\s+/g, ' ').trim().startsWith('You alone.md'), true, await mine.innerText());

    assert.deepEqual(errors, []);
    console.log(`PASS ${width}px: paperclip, paste and drop make chips; refusal, remove, upload wait and failure; request body, thread, reload and a file-only send.`);
  } finally {
    await context.close();
  }
}

await check(1440, 950);
await check(390, 844);
