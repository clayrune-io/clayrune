#!/usr/bin/env node
// Unit 14b fix round 3 (Fenn's third review, 2026-12-09), against the fake server in
// _desk-autopilot-fake.mjs. Findings 1 and 2 run on the real routes in
// desk-v1-live-autopilot-round3.mjs.
//
//   3.  An Autopilot answer that lands while a post's Date and time sheet is open waits
//       for the sheet. The press that closes the sheet still reaches the filter it was
//       aimed at: one physical click on To review, pressed afterwards.
//
// RUN   node tools/smoke/desk-v1-autopilot-round3.mjs
import assert from 'node:assert/strict';
import { boot } from './_desk-autopilot-fake.mjs';

const settle = (page, ms = 500) => page.waitForTimeout(ms);
const funded = (ws) => { ws.pieces = ws.pieces.filter((p) => p.id === 'covered'); ws.campaigns[0].how.budget = { source: 'own', amount: 100 }; };

async function theFirstClickOnAFilterCloseTheSheetAndPresses(width) {
  const t = await boot({ width, mutate: funded });
  try {
    t.srv.turnOn();
    await t.page.evaluate((next) => Object.assign(window.DeskV1Store.state().campaigns[0], next), t.srv.v1());
    t.srv.stop();
    await t.page.evaluate(() => window.DeskV1Store.load({ force: true }));
    await t.home();
    await t.page.evaluate(() => window.DeskV1AutopilotMarks.refresh());
    await settle(t.page, 200);
    // A grant arrives, the calendar asks, and the person opens the post's Date and time sheet while the read is out.
    t.srv.turnOn();
    let release;
    t.srv.hold.review = new Promise((resolve) => { release = resolve; });
    await t.page.evaluate((next) => Object.assign(window.DeskV1Store.state().campaigns[0], next), t.srv.v1());
    await t.home();
    await settle(t.page, 200);
    const chip = t.calendar.locator('[data-chip-version="covered-v"]').first();
    await chip.waitFor();
    await chip.hover();
    const more = t.calendar.locator('[data-cal-preview-version="covered-v"] [data-post-actions]').first();
    await more.focus();
    await more.press('Enter');
    await t.page.locator('.desk-v1-post-actions-menu [data-menu-date-time]').click();
    const sheet = t.page.locator('[data-cal-detail]');
    await sheet.waitFor();
    release();                                         // the answer lands with the sheet open
    delete t.srv.hold.review;
    await settle(t.page, 700);
    assert.equal(await sheet.count(), 1, 'the sheet is still open after the answer landed');
    // One physical click, outside the sheet: it closes the sheet and is the press on the control. At phone width
    // the sheet covers the filters, so the control is the Unscheduled button below it; the lost repaint is the same.
    const phone = width < 700;
    const target = phone ? t.calendar.locator('[data-home-tray-sheet]') : t.calendar.locator('[data-home-filter="review"]');
    await target.scrollIntoViewIfNeeded();
    const box = await target.boundingBox();
    await t.page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    await settle(t.page, 700);
    assert.equal(await sheet.count(), 0, 'the click closed the sheet');
    assert.equal(await target.getAttribute(phone ? 'aria-expanded' : 'aria-pressed'), 'true',
      `that one click also reached ${phone ? 'the Unscheduled button' : 'To review'}, and it stayed`);
    const errors = t.errors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
    assert.deepEqual(errors, [], 'no page errors');
  } finally { await t.context.close().catch(() => {}); }
}

let failed = 0;
for (const width of [1440, 390]) {
  try { await theFirstClickOnAFilterCloseTheSheetAndPresses(width); console.log(`  ok   3 first click on To review closes the sheet and presses it (${width})`); }
  catch (error) { failed += 1; console.log(`  FAIL 3 (${width}): ${String(error.message).split('\n').slice(0, 6).join(' | ')}`); }
}
console.log(`desk-v1-autopilot-round3: ${failed ? 'FAIL' : 'PASS'} (${2 - failed} of 2; fake server)`);
process.exit(failed ? 1 : 0);
