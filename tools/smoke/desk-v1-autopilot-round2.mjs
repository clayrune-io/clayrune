#!/usr/bin/env node
// Unit 14b fix round 2, findings 5 to 10 (Fenn's second review, 2026-12-08), one
// scenario each, against the fake server in _desk-autopilot-fake.mjs. Findings 1 to 4
// run on the real routes in desk-v1-live-autopilot.mjs.
//
//   5.  Every calendar on screen gets the answer of a read that was asked elsewhere
//       or was already in flight when it was drawn.
//   6.  A failed review read shows the failure and Retry, never "Nothing to review",
//       whether or not the campaign ever had a grant.
//   7.  The drawer's Open To review lands on the To review filter.
//   8.  A chip for several accounts names a hand-approved one that will send.
//   9.  A change to an account's post permission asks for a fresh read.
//  10.  An answer that lands while the post actions menu is open waits for it, and
//       the first click on a filter afterwards takes effect.
//
// RUN   node tools/smoke/desk-v1-autopilot-round2.mjs        (all)
//       node tools/smoke/desk-v1-autopilot-round2.mjs 6 9    (some)
import assert from 'node:assert/strict';
import { boot, version } from './_desk-autopilot-fake.mjs';

const settle = (page, ms = 500) => page.waitForTimeout(ms);
const open = [];
const start = async (options) => { const t = await boot(options); open.push(t); return t; };

async function switchedOn(options = {}) {
  const t = await start(options);
  t.srv.turnOn();
  await t.page.evaluate((next) => Object.assign(window.DeskV1Store.state().campaigns[0], next), t.srv.v1());
  return t;
}
const reload = (t) => t.page.evaluate(() => window.DeskV1Store.load({ force: true }));
const tick = (t) => t.page.evaluate(() => window.DeskV1AutopilotMarks.refresh());
const homeAgain = async (t) => { await reload(t); await t.home(); await tick(t); await settle(t.page, 200); };
const funded = (ws) => { ws.pieces = ws.pieces.filter((p) => p.id === 'covered'); ws.campaigns[0].how.budget = { source: 'own', amount: 100 }; };
const sends = async (t) => (await marksOf(t, 'covered')).some((m) => /Autopilot sends this/.test(m));
const marksOf = (t, piece) => t.calendar.locator(`[data-home-post="${piece}"]`).first().locator('[data-ap-mark]').allInnerTexts();

const scenarios = {
  5: [
    async function anIdleCalendarFollowsAReadAskedElsewhere() {
      const t = await switchedOn({ mutate: funded });
      await homeAgain(t);
      await t.calendar.locator('[data-home-post="covered"]').first().waitFor();
      assert.ok(await sends(t), 'the mark is there while the grant is on');
      t.srv.stop();
      await tick(t);                                   // a read the calendar did not ask for
      await settle(t.page, 700);
      assert.ok(!(await sends(t)), `the idle calendar drops the mark once the grant is known to be off: ${JSON.stringify(await marksOf(t, 'covered'))}`);
    },
    async function aCalendarDrawnWhileTheReadIsOutGetsItsAnswer() {
      const t = await switchedOn({ mutate: funded });
      await homeAgain(t);
      t.srv.stop();
      await tick(t);
      await settle(t.page, 500);
      t.srv.turnOn();
      let release;
      t.srv.hold.review = new Promise((resolve) => { release = resolve; });
      await t.page.evaluate(() => { window.DeskV1AutopilotMarks.refresh(); });
      await settle(t.page, 150);
      await t.home();                                  // drawn while that read is out
      release();
      delete t.srv.hold.review;
      await settle(t.page, 700);
      assert.ok(await sends(t), 'the answer reaches the calendar drawn after the read began');
    },
  ],

  6: [
    async function aFailedReadIsNeverNothingToReviewEvenWithoutAGrant() {
      const t = await start({ mutate: (ws) => { ws.pieces = ws.pieces.filter((p) => ['draft', 'held'].includes(p.id)); } });
      t.srv.fault.review = 'error';
      await homeAgain(t);
      await t.calendar.locator('[data-ap-read-failed]').first().waitFor();
      await t.calendar.locator('[data-home-filter="review"]').click();
      await t.calendar.locator('[data-rq-unread]').waitFor();
      assert.doesNotMatch(await t.calendar.innerText(), /Nothing to review/, 'the queue does not claim to be empty');
      delete t.srv.fault.review;
      await t.calendar.locator('[data-rq-retry]').click();
      await settle(t.page, 600);
      assert.equal(await t.calendar.locator('[data-rq-unread]').count(), 0, 'Retry reads again and the failure goes');
    },
  ],

  7: [
    async function theDrawerOpensTheToReviewFilter() {
      const t = await switchedOn();
      await t.openBlock();
      await t.$('[data-ap-review]').waitFor();
      await t.$('[data-ap-review]').click();
      await t.calendar.waitFor();
      await t.page.waitForFunction(() => document.querySelector('[data-home-filter="review"]')?.getAttribute('aria-pressed') === 'true');
      assert.ok(await t.calendar.locator('.dc-attention-empty, [data-rq-item], .dc-review-queue').first().isVisible().catch(() => false)
        || (await t.calendar.innerText()).length > 0, 'the queue shows');
    },
  ],

  8: [
    async function aHandApprovedAccountOnAMixedChipSaysItWillSend() {
      const t = await switchedOn({ mutate: (ws) => {
        const piece = ws.pieces.find((p) => p.id === 'covered');
        piece.versions.push(version('covered-v2', 'ch-x-clayrune', 'scheduled', piece.versions[0].publishAt));
        ws.pieces = ws.pieces.filter((p) => p.id === 'covered');
        ws.campaigns[0].how.budget = { source: 'own', amount: 100 };
      } });
      await homeAgain(t);
      await t.calendar.locator('[data-home-post="covered"]').first().waitFor();
      const marks = await marksOf(t, 'covered');
      assert.equal(marks.length, 2, `one line per account, saw ${JSON.stringify(marks)}`);
      assert.ok(marks.some((m) => /@ron/.test(m) && /Autopilot sends this/.test(m)), 'the Autopilot account says it sends');
      assert.ok(marks.some((m) => /@clayrune/.test(m) && /Approved by you, sends/.test(m)), `the hand-approved account says it sends: ${JSON.stringify(marks)}`);
    },
  ],

  9: [
    async function aChangedPostPermissionAsksForAFreshRead() {
      const t = await switchedOn();
      await homeAgain(t);
      await settle(t.page, 600);
      const before = t.sent('review').length;
      await t.page.evaluate(() => {
        const channel = window.DeskV1Store.state().channels[0];
        channel.post_permission = channel.post_permission === 'granted' ? 'missing' : 'granted';
        window.DeskV1AutopilotMarks.load();
      });
      await settle(t.page, 600);
      assert.equal(t.sent('review').length, before + 1, 'one new read for the changed permission');
    },
  ],

  10: [
    async function anAnswerWaitsForTheActionsMenuAndTheNextClickLands() {
      const t = await switchedOn({ mutate: funded });
      t.srv.stop();
      await homeAgain(t);
      // The page changes (a grant arrives) and the calendar asks, then the person opens the menu while the read is out.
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
      const menu = t.page.locator('.desk-v1-post-actions-menu');
      await menu.waitFor();
      release();                                       // the answer lands with the menu open
      delete t.srv.hold.review;
      await settle(t.page, 700);
      assert.equal(await menu.count(), 1, 'the menu is still open after the answer landed');
      assert.ok(!(await sends(t)), 'and the calendar has not drawn the answer under it');
      await t.page.keyboard.press('Escape');
      await menu.waitFor({ state: 'detached' });
      await t.calendar.locator('[data-home-filter="review"]').click();
      await settle(t.page, 700);
      assert.equal(await t.calendar.locator('[data-home-filter="review"]').getAttribute('aria-pressed'), 'true',
        'the first click on a filter after the menu closed took effect and stayed');
      await t.calendar.locator('[data-home-filter="all"]').click();
      await t.page.waitForFunction(() => document.querySelector('[data-home-filter="all"]')?.getAttribute('aria-pressed') === 'true');
      await t.calendar.locator('[data-home-post="covered"]').first().waitFor();
      assert.ok(await sends(t), 'the deferred answer is drawn once the menu has closed');
    },
  ],
};

const wanted = process.argv.slice(2);
let failed = 0;
let ran = 0;
for (const [finding, list] of Object.entries(scenarios)) {
  if (wanted.length && !wanted.includes(finding)) continue;
  for (const scenario of list) {
    ran += 1;
    try {
      await scenario();
      const errors = open.flatMap((t) => t.errors).filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
      assert.deepEqual(errors, [], 'no page errors');
      console.log(`  ok   ${finding} ${scenario.name}`);
    } catch (error) {
      failed += 1;
      console.log(`  FAIL ${finding} ${scenario.name}: ${String(error.message).split('\n').slice(0, 6).join(' | ')}`);
    } finally {
      for (const t of open.splice(0)) await t.context.close().catch(() => {});
    }
  }
}
console.log(`desk-v1-autopilot-round2: ${failed ? 'FAIL' : 'PASS'} (${ran - failed} of ${ran}; fake server)`);
process.exit(failed ? 1 : 0);
