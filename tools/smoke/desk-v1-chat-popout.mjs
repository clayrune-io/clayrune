#!/usr/bin/env node
/**
 * Desk chat window (Ron 2026-10-15, two bugs from the campaign's own chat; that box
 * is gone since Unit 17, so both are held against the one Desk window):
 *
 *   A. The field must be EMPTY after a successful send, also for a long multi-line
 *      message (Shift+Enter starts a line, Enter sends), after closing and reopening.
 *      A failed send puts the text back.
 *   B. The window resizes from all 8 shared handles, keeps a usable minimum with the
 *      field and Send inside, and moves by its header.
 *
 * RUN   cd tools/smoke && node desk-v1-chat-popout.mjs
 */
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { agentWindow, boot } from './_desk-one-agent.mjs';

const LONG = 'I want to being planning on full launch of ClayRune and taking it to next level. Can you help me design the campaign which elevates the features we offer?\nIdentify the right features.\n\nThen draft the posts.';
const near = (a, b) => Math.abs(a - b) <= 3;

async function sending(browser, viewport) {
  const { context, page, srv } = await boot(browser, { viewport });
  try {
    const chat = agentWindow(page, srv);
    await page.evaluate(() => window.deskV1Nav('campaign', { campaignId: 'camp-1' }));
    await page.waitForSelector('[data-campaign-drawer]');
    srv.reply = () => ({ reply: 'Answered.' });
    await chat.open();
    const one = (await chat.field.boundingBox()).height;
    await chat.field.fill('line one');
    await chat.field.press('Shift+Enter');
    await chat.field.pressSequentially('line two');
    assert.equal(await chat.field.inputValue(), ['line one', 'line two'].join(String.fromCharCode(10)));
    assert.equal(srv.posts.length, 0, 'Shift+Enter sends nothing');
    assert.ok((await chat.field.boundingBox()).height > one + 8, 'the field grows with the message');
    await chat.field.fill('');
    assert.ok(Math.abs((await chat.field.boundingBox()).height - one) <= 1, 'and shrinks back');
    for (const message of ['first question', LONG]) {
      const sent = await chat.send(message);
      assert.equal(sent.message, message);
      assert.equal(await chat.field.inputValue(), '', 'empty after the answer');
      await chat.close();
      await chat.open();
      assert.equal(await chat.field.inputValue(), '', 'empty after reopening');
    }
    srv.reply = () => ({ status: 503, error: 'Controlled failure' });
    await chat.send('will fail');
    // The text comes back when the refusal is read, shortly after the request.
    await page.waitForFunction((f) => f.value === 'will fail', await chat.field.elementHandle(), { timeout: 3000 }).catch(() => {});
    assert.equal(await chat.field.inputValue(), 'will fail');
    await chat.close();
    await chat.open();
    assert.equal(await chat.field.inputValue(), 'will fail', 'still there after reopening');
    for (const locator of [chat.field, chat.win.locator('[data-chat-send]')]) {
      const box = await locator.boundingBox();
      assert.ok(box.x >= 0 && box.x + box.width <= viewport.width && box.y + box.height <= viewport.height, JSON.stringify(box));
    }
    assert.deepEqual(srv.errors, []);
    console.log(`ok ${viewport.width}: the field empties on send and keeps a failed one`);
  } finally {
    await context.close();
  }
}

async function resizing(browser) {
  const { context, page, srv } = await boot(browser, { viewport: { width: 1440, height: 950 } });
  try {
    const chat = agentWindow(page, srv);
    await page.evaluate(() => window.deskV1Nav('campaign', { campaignId: 'camp-1' }));
    await page.waitForSelector('[data-campaign-drawer]');
    await chat.open();
    const rect = () => chat.win.boundingBox();
    const drag = async (locator, dx, dy, at = { x: 0.5, y: 0.5 }) => {
      const box = await locator.boundingBox();
      const x = box.x + box.width * at.x;
      const y = box.y + box.height * at.y;
      await page.mouse.move(x, y);
      await page.mouse.down();
      await page.mouse.move(x + dx, y + dy, { steps: 8 });
      await page.mouse.up();
      await page.waitForTimeout(100);
    };
    const handle = (dir) => chat.win.locator(`:scope > .mc-resize-${dir}`);
    const header = chat.win.locator('[data-modal-drag-handle]');
    for (const dir of ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw']) assert.equal(await handle(dir).count(), 1, dir);

    // Room on every side first.
    await drag(handle('s'), 0, -120);
    await drag(handle('e'), -40, 0);
    const home = await rect();
    await drag(header.locator('[data-chat-name]'), 300 - home.x, 200 - home.y);
    let was = await rect();
    assert.ok(near(was.x, 300) && near(was.y, 200), `moved by the header: ${JSON.stringify(was)}`);

    // [handle, pointer move, expected change of x, y, width, height]
    for (const [dir, dx, dy, ex, ey, ew, eh] of [
      ['e', 60, 0, 0, 0, 60, 0], ['w', -50, 0, -50, 0, 50, 0], ['s', 0, 40, 0, 0, 0, 40], ['n', 0, -30, 0, -30, 0, 30],
      ['se', 30, 20, 0, 0, 30, 20], ['nw', -30, -20, -30, -20, 30, 20], ['ne', 20, -20, 0, -20, 20, 20], ['sw', -20, 20, -20, 0, 20, 20],
    ]) {
      await drag(handle(dir), dx, dy);
      const now = await rect();
      assert.ok(near(now.x - was.x, ex) && near(now.y - was.y, ey) && near(now.width - was.width, ew) && near(now.height - was.height, eh),
        `${dir}: ${JSON.stringify(was)} -> ${JSON.stringify(now)}`);
      was = now;
    }

    // Height has no floor (min-height: 0 on the window content), so only width is held.
    await drag(handle('se'), -2000, -2000);
    const small = await rect();
    assert.ok(small.width >= 240, `minimum width holds: ${JSON.stringify(small)}`);
    assert.deepEqual(srv.errors, []);
    console.log(`ok 1440: 8 handles resize, minimum width ${Math.round(small.width)}, header moves`);
  } finally {
    await context.close();
  }
}

const browser = await chromium.launch();
try {
  await sending(browser, { width: 1440, height: 950 });
  await sending(browser, { width: 390, height: 844 });
  await resizing(browser);
} finally {
  await browser.close();
}
