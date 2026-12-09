#!/usr/bin/env node
// Fenn's seven merge blockers on unit 14b (2026-12-08 review), one scenario each,
// against the fake server in _desk-autopilot-fake.mjs. Every scenario here failed
// on 09f610a4.
//
// RUN   node tools/smoke/desk-v1-autopilot-blockers.mjs        (all)
//       node tools/smoke/desk-v1-autopilot-blockers.mjs 1 4    (some)
import assert from 'node:assert/strict';
import { boot, version } from './_desk-autopilot-fake.mjs';

const UNKNOWN = 'Could not confirm whether Autopilot is on. Reload.';
const FAILED_READ = 'Could not load what Autopilot will send.';
const settle = (page, ms = 400) => page.waitForTimeout(ms);
// Every browser a scenario opens, so a failed one leaves none behind.
const open = [];
const start = async (options) => { const t = await boot(options); open.push(t); return t; };

async function toConfirm(t) {
  await t.openBlock();
  await t.$('[data-ap-preview]').click();
  await t.$('[data-ap-activate]').waitFor();
  await t.$('[data-ap-activate]').click();
  await t.sheet.waitFor();
}
async function switchedOn(options = {}) {
  const t = await start({ ...options, mutate: options.mutate });
  t.srv.turnOn();
  await t.page.evaluate((next) => Object.assign(window.DeskV1Store.state().campaigns[0], next), t.srv.v1());
  await t.openBlock();
  await t.$('[data-ap-state="on"]').waitFor();
  return t;
}
async function openLimits(t) {
  await t.openPanel('limits');
  await t.page.locator('[data-how-limit="per_week"]').waitFor();
}
async function setLimit(t, name, value) {
  const input = t.page.locator(`[data-how-limit="${name}"]`);
  await input.fill(value);
  await input.blur();
}

const scenarios = {
  // 1. Uncertain writes.
  1: [
    async function activateReplyLost(t) {
      await toConfirm(t);
      t.srv.fault.activate = 'lose';
      await t.sheet.locator('[data-confirm-accept]').click();
      await t.passcode();
      await settle(t.page);
      if (await t.passInput.count()) await t.cancelPasscode();
      await t.$('[data-ap-state="on"]').waitFor();
      assert.equal(await t.$('[data-ap-activate]').count(), 0);
    },
    async function activateReplyAndReadBothLost(t) {
      await toConfirm(t);
      t.srv.fault.activate = 'lose';
      await t.sheet.locator('[data-confirm-accept]').click();
      await t.passcode();
      await settle(t.page);
      t.srv.fault.workspace = 'down';
      if (await t.passInput.count()) await t.cancelPasscode();
      await t.$('[data-ap-unknown]').waitFor();
      assert.match(await t.$('[data-ap-unknown]').innerText(), new RegExp(UNKNOWN.replace(/[.]/g, '\\.')));
      assert.equal(await t.$('[data-ap-activate], [data-ap-preview]').count(), 0, 'no way to Activate while unknown');
      // Closing and reopening does not forget that it is unknown.
      await t.home();
      await t.openBlock();
      await t.$('[data-ap-unknown]').waitFor();
      delete t.srv.fault.workspace;
      await t.$('[data-ap-reload]').click();
      await t.$('[data-ap-state="on"]').waitFor();
    },
    async function alreadyEnabledAdoptsTheCampaign(t) {
      await toConfirm(t);
      t.srv.turnOn();                                   // another tab got there first
      await t.sheet.locator('[data-confirm-accept]').click();
      await t.passcode();
      await t.$('[data-ap-state="on"]').waitFor();
      assert.equal(t.sent('preview').length, 1, 'no new proposed preview is read');
    },
    async function offReplyLost() {
      const t = await switchedOn();
      t.srv.fault.off = 'lose';
      await t.$('[data-ap-turn-off]').click();
      await t.sheet.locator('[data-confirm-accept]').click();
      await t.$('[data-ap-state="off"]').waitFor();
      assert.equal(await t.page.getByText('Autopilot is still on').count(), 0);
      },
    async function offReplyAndReadBothLost() {
      const t = await switchedOn();
      t.srv.fault.off = 'lose';
      t.srv.fault.workspace = 'down';
      await t.$('[data-ap-turn-off]').click();
      await t.sheet.locator('[data-confirm-accept]').click();
      await t.$('[data-ap-unknown]').waitFor();
      assert.equal(await t.page.getByText('Autopilot is still on').count(), 0);
      assert.equal(await t.$('[data-ap-activate], [data-ap-preview]').count(), 0);
      },
    async function limitSaveReplyLost() {
      const t = await switchedOn();
      t.srv.fault.patch = 'lose';
      await t.field('per_week', '2');
      await settle(t.page, 700);
      assert.equal(t.camp.plan.cadence.per_week, 2, 'the server committed it');
      assert.equal(await t.$('[data-ap-field="per_week"]').inputValue(), '2', 'and the block shows what the server says');
      assert.equal(await t.$('[data-ap-error]').count(), 0);
      },
  ],

  // 2. A raise is measured against the saved limits, not the original grant.
  2: [
    async function raiseBelowTheGrantInTheBlock() {
      const t = await switchedOn();                     // approved at 4 a week
      await t.field('per_week', '1');
      await t.$('[data-ap-sent-back]').waitFor();
      await t.field('per_week', '3');
      await t.$('[data-ap-raise]').waitFor({ timeout: 2500 });
      assert.match(await t.$('[data-ap-raise]').innerText(), /Posts a week 1 to 3/);
      assert.equal(t.sent('patch').length, 1, 'nothing is saved before the person confirms');
      },
    async function raiseBelowTheGrantInLimits() {
      const t = await switchedOn();
      await openLimits(t);
      await setLimit(t, 'per_week', '1');
      await settle(t.page);
      assert.equal(t.sent('patch').length, 1);
      await setLimit(t, 'per_week', '3');
      await t.sheet.waitFor({ timeout: 2500 });
      assert.match(await t.sheet.innerText(), /Posts a week 1 to 3/);
      assert.equal(t.sent('patch').length, 1, 'nothing is saved before the person confirms');
      },
  ],

  // 3. Review next opens the post it names.
  3: [
    async function reviewNextOnAScheduledException() {
      const t = await start({ mutate: (ws) => {
        ws.pieces = ws.pieces.filter((p) => ['covered', 'stuck'].includes(p.id));
        // The only exception: a post approved by hand whose account is signed out.
        const other = ws.accounts.find((a) => a.id !== 'ch-x-ron');
        other.publish = { ready: false, reason: 'signed out', unattended_ok: false };
        ws.pieces.find((p) => p.id === 'stuck').versions[0].channelId = other.id;
        ws.campaigns[0].how.budget = { source: 'own', amount: 100 };
      } });
      t.srv.turnOn();
      await t.page.evaluate(() => window.DeskV1Store.load({ force: true }).then(() => window.deskV1JumpTo('home', {})));
      await t.calendar.locator('[data-home-filter="review"]').click();
      const next = t.calendar.locator('[data-cal-review-next="stuck-v"]');
      await next.waitFor();
      await next.click();
      await settle(t.page, 900);
      const shown = await t.page.evaluate(() => document.body.innerText
        + [...document.querySelectorAll('textarea')].map((node) => node.value).join(' '));
      assert.match(shown, /Approved by hand earlier\.|Title stuck/);
      assert.equal(await t.page.getByRole('button', { name: /Approve and schedule/ }).count(), 0, 'no other post’s Approve');
      assert.equal(await t.page.locator('.desk-v1-review-empty').count(), 0);
      },
  ],

  // 4. Times are publishAt; anything that changes eligibility is read again.
  4: [
    async function waitingPostPastTheHorizonKeepsItsTime(t) {
      await t.openBlock();
      await t.$('[data-ap-preview]').click();
      const box = t.$('[data-ap-waiting]');
      await box.waitFor();
      assert.match(await box.innerText(), /Jan 5/);
      assert.doesNotMatch(await box.innerText(), /No time set/);
    },
    async function everyEligibilityChangeIsReadAgain() {
      const t = await start();
      t.srv.turnOn();
      await t.page.evaluate((next) => Object.assign(window.DeskV1Store.state().campaigns[0], next), t.srv.v1());
      await t.home();
      await t.page.evaluate(() => window.DeskV1AutopilotMarks.refresh());
      const reads = () => t.sent('review').length;
      const changes = {
        time: () => { window.DeskV1Store.state().families[0].versions[0].publishAt = '2026-12-09T11:00:00-08:00'; },
        'post text': () => { window.DeskV1Store.state().families[0].body = 'Edited shared text.'; },
        attachments: () => { window.DeskV1Store.state().families[0].assets = [{ id: 'a1', kind: 'image' }]; },
        account: () => { window.DeskV1Store.state().families[1].versions[0].channelId = 'ch-li-ron'; },
        'sign-in': () => { window.DeskV1Store.state().channels[0].publish = { ready: false, reason: 'signed out' }; },
        'sign-in identity': () => { window.DeskV1Store.state().families[0].versions[0].signInKey = 'moved'; },
      };
      for (const [what, change] of Object.entries(changes)) {
        await settle(t.page, 100);
        const before = reads();
        await t.page.evaluate(change);
        await t.page.evaluate(() => window.DeskV1AutopilotMarks.load(() => {}));
        await settle(t.page, 100);
        assert.equal(reads(), before + 1, `a changed ${what} is read once`);
      }
      },
  ],

  // 5. An idle drawer is quiet.
  5: [
    async function idleDrawerDoesNotRead() {
      const t = await start();
      t.srv.turnOn();
      t.srv.drift = 1;                                   // a due post: every answer differs
      await t.page.evaluate((next) => Object.assign(window.DeskV1Store.state().campaigns[0], next), t.srv.v1());
      await t.openBlock();
      await settle(t.page, 800);
      const before = t.sent('review').length;
      await settle(t.page, 1500);
      assert.equal(t.sent('review').length, before, 'no reads while nothing changes');
      assert.ok(before <= 3, `opening the drawer reads once or so, not ${before} times`);
      },
    async function aReadNeverRepaintsTheFieldBeingTypedIn() {
      const t = await start();
      t.srv.turnOn();
      t.srv.drift = 1;
      let release;
      await t.page.evaluate((next) => Object.assign(window.DeskV1Store.state().campaigns[0], next), t.srv.v1());
      await t.openBlock();
      await settle(t.page, 600);
      t.srv.hold.review = new Promise((resolve) => { release = resolve; });
      await t.page.evaluate(() => { window.DeskV1AutopilotMarks.refresh(); });
      const input = t.$('[data-ap-field="per_week"]');
      await input.focus();
      await input.fill('2');
      release();
      delete t.srv.hold.review;
      await settle(t.page, 500);
      assert.equal(await input.inputValue(), '2', 'what was typed is still there');
      assert.ok(await input.evaluate((node) => node === document.activeElement), 'and still has the cursor');
      },
    async function aHiddenPanelIsLeftAlone() {
      const t = await start();
      t.srv.turnOn();
      await t.page.evaluate((next) => Object.assign(window.DeskV1Store.state().campaigns[0], next), t.srv.v1());
      let release;
      t.srv.hold.review = new Promise((resolve) => { release = resolve; });
      await t.openBlock();
      await t.openPanel('limits');
      release();
      delete t.srv.hold.review;
      await settle(t.page);
      assert.equal(await t.page.locator('[data-campaign-editor="launch"] *').count(), 0, 'the hidden editor stays empty');
      },
  ],

  // 6. Click or tap only.
  6: [
    async function keysAndScriptsAreRefused(t) {
      const refused = async (target, nothing, what) => {
        for (const key of ['Enter', ' ']) {
          await target().focus();
          await t.page.keyboard.press(key);
          await settle(t.page, 80);
          await nothing(`${key === ' ' ? 'Space' : key} on ${what}`);
        }
        await target().evaluate((node) => node.click());
        await settle(t.page, 80);
        await nothing(`a scripted click on ${what}`);
      };
      await t.openBlock();
      await t.$('[data-ap-preview]').click();
      await t.$('[data-ap-include]').waitFor();
      const previews = t.sent('preview').length;
      await refused(() => t.$('[data-ap-include]'), async (how) => {
        assert.equal(await t.$('[data-ap-include]').isChecked(), false, `${how} does not tick it`);
        assert.equal(t.sent('preview').length, previews, `${how} sends nothing`);
      }, 'the waiting box');
      await refused(() => t.$('[data-ap-activate]'), async (how) => assert.equal(await t.sheet.count(), 0, `${how} does not Activate`), 'Activate');
      await t.$('[data-ap-waiting] label span').click();
      await t.page.waitForFunction(() => document.querySelector('[data-ap-include]')?.checked
        && !document.querySelector('[data-ap-include]').disabled);
      await t.$('[data-ap-activate]').click();
      await t.sheet.waitFor();
      await refused(() => t.sheet.locator('[data-confirm-accept]'), async (how) => {
        assert.equal(await t.sheet.count(), 1, `${how} does not Confirm`);
        assert.equal(await t.passInput.count(), 0, `${how} asks for no passcode`);
      }, 'Confirm');
    },
    async function theRaiseConfirmInTheBlock() {
      const t = await switchedOn();
      await t.field('per_week', '9');
      const save = t.$('[data-ap-raise-save]');
      await save.waitFor();
      for (const key of ['Enter', ' ']) {
        await save.focus();
        await t.page.keyboard.press(key);
      }
      await save.evaluate((node) => node.click());
      await settle(t.page);
      assert.equal(t.sent('patch').length, 0, 'neither keys nor a script save a raise');
      let release;
      t.srv.hold.review = new Promise((resolve) => { release = resolve; });
      t.srv.hold.patch = t.srv.hold.review;
      await save.click();
      assert.ok(await t.page.evaluate(() => document.querySelector('[data-ap-raise-save]')?.disabled ?? true), 'it disables on the first click');
      release();
      delete t.srv.hold.review;
      delete t.srv.hold.patch;
      await t.$('[data-ap-state="off"]').waitFor();
      assert.equal(t.sent('patch').length, 1);
      },
    async function theRaiseConfirmInLimits() {
      const t = await switchedOn();
      await openLimits(t);
      await setLimit(t, 'per_week', '9');
      await t.sheet.waitFor();
      const accept = t.sheet.locator('[data-confirm-accept]');
      for (const key of ['Enter', ' ']) {
        await accept.focus();
        await t.page.keyboard.press(key);
      }
      await accept.evaluate((node) => node.click());
      await settle(t.page);
      assert.equal(t.sent('patch').length, 0);
      assert.equal(await t.sheet.count(), 1);
      await accept.click();
      await settle(t.page);
      assert.equal(t.sent('patch').length, 1);
      },
  ],

  // 7. A failed read is a failure, and the block believes the newest answer.
  7: [
    async function firstReadFails() {
      const t = await start();
      t.srv.turnOn();
      t.srv.fault.review = 'error';
      await t.page.evaluate((next) => Object.assign(window.DeskV1Store.state().campaigns[0], next), t.srv.v1());
      await t.openBlock();
      await t.$('[data-ap-read-failed]').waitFor();
      assert.match(await t.$('[data-ap-read-failed]').innerText(), new RegExp(FAILED_READ));
      assert.doesNotMatch(await t.block.innerText(), /Nothing is scheduled to go out/);
      delete t.srv.fault.review;
      await t.$('[data-ap-read-failed] button').click();
      await t.$('[data-ap-next] li strong').first().waitFor();
      },
    async function readAfterALowerFails() {
      const t = await switchedOn();
      await t.$('[data-ap-next] li strong').first().waitFor();
      await t.page.evaluate(() => {
        const api = window.DeskV1Store.api;
        let patched = false;
        window.DeskV1Store.api = (method, url, body) => {
          if (method === 'PATCH') patched = true;
          if (patched && url === '/api/desk/review') return Promise.reject(new Error('lost'));
          return api(method, url, body);
        };
      });
      await t.field('per_week', '1');
      await t.$('[data-ap-read-failed]').first().waitFor();
      await settle(t.page);
      assert.doesNotMatch(await t.block.innerText(), /No post was sent back|Nothing is scheduled/);
      },
    async function aSecondTabTurnedItOff() {
      const t = await switchedOn();
      await t.home();
      t.srv.stop();
      await t.openBlock();
      await t.$('[data-ap-state="off"]').waitFor();
      },
  ],
};

const wanted = process.argv.slice(2);
// What a scenario that takes no browser of its own is given.
const defaults = {
  4: { mutate: (ws) => { ws.pieces.find((p) => p.id === 'held').versions[0].publishAt = '2027-01-05T10:00:00-08:00'; } },
};
let failed = 0;
let ran = 0;
for (const [blocker, list] of Object.entries(scenarios)) {
  if (wanted.length && !wanted.includes(blocker)) continue;
  for (const scenario of list) {
    ran += 1;
    try {
      await scenario(scenario.length ? await start(defaults[blocker]) : undefined);
      const errors = open.flatMap((t) => t.errors).filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
      assert.deepEqual(errors, [], 'no page errors');
      console.log(`  ok   ${blocker} ${scenario.name}`);
    } catch (error) {
      failed += 1;
      console.log(`  FAIL ${blocker} ${scenario.name}: ${String(error.message).split('\n').slice(0, 6).join(' | ')}`);
    } finally {
      for (const t of open.splice(0)) await t.context.close().catch(() => {});
    }
  }
}
console.log(`desk-v1-autopilot-blockers: ${failed ? 'FAIL' : 'PASS'} (${ran - failed} of ${ran}; fake server)`);
process.exit(failed ? 1 : 0);
