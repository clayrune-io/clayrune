#!/usr/bin/env node
// An Unscheduled post reads as draggable at rest, and while it is dragged a
// block (type, title, thumbnail, where it would land) follows the pointer. The
// drop still schedules the post on the day it was dropped on. 1440 with the
// mouse, 390 with a long-press touch, warm and dark. Real SPA, stubbed routes.
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { chromium } from 'playwright';
import { desk, root, version } from './_desk-calendar-harness.mjs';

const SHOTS = resolve(root, '_scratch/tray_drag_block');
mkdirSync(SHOTS, { recursive: true });
const DAY = '2026-12-09';

async function run(browser, width, tone) {
  const tag = `${width} ${tone}`;
  const { page, phone, calendar, press, writes, errors, until, piece } = await desk(browser, {
    width, tone,
    pieces: [
      { id: 'tb-one', title: 'Waiting for a yes (extra film)', versions: [version('tb-one-x', 'ch-x-ron', 'drafting')],
        assets: [{ kind: 'image', src: '/assets/claydo-idle.webp', title: 'Attached picture' }] },
      { id: 'tb-two', title: 'A plain second post', versions: [version('tb-two-x', 'ch-x-ron', 'drafting')] },
    ],
  });
  if (phone) await press(page.locator('[data-home-tray-sheet]'));
  const card = calendar.locator('[data-home-tray-post="tb-one"]');
  await card.waitFor();
  await card.scrollIntoViewIfNeeded();

  // At rest: grab cursor, a grip, nothing selectable; buttons keep their own cursor.
  const rest = await card.evaluate((el) => {
    const style = getComputedStyle(el), grip = getComputedStyle(el, '::before');
    return { cursor: style.cursor, select: style.userSelect, grip: grip.content, gripWidth: parseFloat(grip.width),
      edit: getComputedStyle(el.querySelector('[data-home-tray-edit]')).cursor,
      info: getComputedStyle(el.querySelector('[data-cal-info]')).cursor };
  });
  assert.equal(rest.cursor, 'grab', tag + ': card shows a grab cursor');
  assert.equal(rest.select, 'none', tag + ': card text is not selectable');
  assert(rest.grip !== 'none' && rest.gripWidth > 0, tag + ': card carries a grip');
  assert.equal(rest.edit, 'pointer', tag + ': the title button keeps its pointer');
  assert.equal(rest.info, 'pointer', tag + ': the info button keeps its pointer');
  await page.screenshot({ path: resolve(SHOTS, `rest-${width}-${tone}.png`) });

  const grab = await card.locator('.dc-tray-meta').first().boundingBox();
  const from = { x: grab.x + grab.width / 2, y: grab.y + grab.height / 2 };
  // Phones drop on the day strip; wider screens drop on the day column itself.
  const day = calendar.locator(phone ? `[data-home-day-pick="${DAY}"]` : `[data-home-day="${DAY}"]`).first();
  const dayBox = await day.boundingBox();
  const to = { x: dayBox.x + dayBox.width / 2, y: dayBox.y + Math.min(dayBox.height / 2, 120) };

  let touch;
  if (phone) {
    const cdp = await page.context().newCDPSession(page);
    const send = (type, p) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints: p ? [{ x: p.x, y: p.y, id: 1 }] : [] });
    touch = {
      down: () => send('touchStart', from),
      move: async (steps) => { for (let i = 1; i <= steps; i += 1) { await send('touchMove', { x: from.x + (to.x - from.x) * i / steps, y: from.y + (to.y - from.y) * i / steps }); await page.waitForTimeout(16); } },
      up: () => send('touchEnd'),
    };
    await touch.down();
    await page.waitForTimeout(550); // long press
    await touch.move(14);
  } else {
    await page.mouse.move(from.x, from.y); await page.mouse.down();
    await page.mouse.move(from.x + 15, from.y, { steps: 3 });
    await page.mouse.move(to.x, to.y, { steps: 10 });
  }

  // Mid-drag: a block, not a line of text; the source dims; no text selected; the day says where it lands.
  const block = page.locator('[data-tray-drag-block="tb-one"]');
  await block.waitFor();
  assert.equal(await page.locator('[data-tray-drag-block]').count(), 1, tag + ': one block follows the pointer');
  assert.equal((await block.locator('[data-tray-drag-type]').textContent()).trim(), 'Post');
  assert.equal((await block.locator('[data-tray-drag-title]').textContent()).trim(), 'Waiting for a yes (extra film)');
  assert.equal(await block.locator('img.dtd-thumb').count(), 1, tag + ': the thumbnail rides along');
  const size = await block.boundingBox();
  assert(size.width >= 110 && size.width <= 260 && size.height >= 70, `${tag}: block is chip-sized, got ${size.width}x${size.height}`);
  const near = Math.hypot(size.x - to.x, size.y - to.y) < 120 || (to.x > size.x - 40 && to.x < size.x + size.width + 40);
  assert(near, tag + ': block sits at the pointer');
  const during = await page.evaluate(() => ({
    selected: getSelection().toString(), ranges: getSelection().rangeCount,
    bodyClass: document.body.classList.contains('desk-v1-tray-dragging'),
    dim: getComputedStyle(document.querySelector('[data-home-tray-post="tb-one"]')).opacity,
    cursor: getComputedStyle(document.body).cursor,
    hover: document.querySelector('.pd-drop-hover')?.dataset.dayKey || null,
  }));
  assert.equal(during.selected, '', tag + ': nothing is selected during the drag');
  assert(during.bodyClass, tag + ': drag marks the page');
  assert(Number(during.dim) < 0.6, tag + ': the picked-up card dims in the tray, opacity ' + during.dim);
  assert.equal(during.cursor, 'grabbing', tag + ': the cursor holds');
  assert.equal(during.hover, DAY, tag + ': the day under the pointer is marked');
  assert.match(await block.locator('[data-tray-drag-where]').textContent(), /^Schedule for .*9/, tag + ': the block names the day');
  await page.screenshot({ path: resolve(SHOTS, `drag-${width}-${tone}.png`) });

  // The drop still schedules the post on that day (noon, local).
  if (phone) await touch.up(); else await page.mouse.up();
  await until(() => writes.some((w) => w.method === 'PATCH' && w.path.endsWith('/tb-one-x') && w.body.scheduled_at), 'the schedule write');
  const saved = writes.find((w) => w.path.endsWith('/tb-one-x') && w.body.scheduled_at).body.scheduled_at;
  const expected = await page.evaluate((key) => new Date(key + 'T12:00:00').toISOString(), DAY);
  assert.equal(new Date(saved).toISOString(), expected, tag + ': scheduled on the day it was dropped on');
  assert.equal(writes.filter((w) => w.path.includes('tb-two')).length, 0, tag + ': the other post is untouched');
  assert.equal(piece('tb-one').versions.length, 1, tag + ': no duplicate destination');
  assert.equal(await page.locator('[data-tray-drag-block]').count(), 0, tag + ': the block is gone after the drop');
  assert.equal(await page.evaluate(() => document.body.classList.contains('desk-v1-tray-dragging')), false);
  assert.deepEqual(errors, [], tag + ': ' + errors.join('; '));
  console.log('PASS', tag);
  await page.close();
}

const browser = await chromium.launch({ headless: true });
try {
  for (const width of [1440, 390]) for (const tone of ['warm', 'dark']) await run(browser, width, tone);
} finally {
  await browser.close();
}
