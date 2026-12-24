#!/usr/bin/env node
// Pictures and video under Autopilot (MC-1301 unit 3): what the preview, the
// confirm step, the on state and To review say about them. Every answer comes from
// the shared fake server in _desk-autopilot-fake.mjs; nothing reaches a real
// workspace and nothing is posted. tests/test_desk_autopilot_media.py pins the
// server's own decisions.
//
// RUN   node tools/smoke/desk-v1-autopilot-media.mjs   (SHOTS=<dir> also saves PNGs)
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { boot } from './_desk-autopilot-fake.mjs';

const SHOTS = process.env.SHOTS || '';
let shots = 0;
async function shot(page, name, target) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  if (target) await target.scrollIntoViewIfNeeded();
  await page.screenshot({ path: resolve(SHOTS, `${name}.png`) });
  shots += 1;
}

const withFiles = (ws) => {
  ws.campaigns[0].how.budget = { source: 'own', amount: 5 };
  const piece = (id) => ws.pieces.find((p) => p.id === id);
  piece('covered').assets = [{ id: 'as-1', kind: 'image', title: 'restore-points.png' }];
  piece('draft').assets = [{ id: 'as-2', kind: 'video', title: 'walkthrough.mp4' }];
};

async function run({ width, height }) {
  const t = await boot({ width, height, mutate: withFiles });
  try {
    const { page, srv, errors, calendar, block, $, sheet } = t;
    const fits = async (what) => {
      const over = await block.evaluate((node) => {
        const box = node.getBoundingClientRect();
        return [...node.querySelectorAll('input, button, li, p, label, span')]
          .filter((n) => n.getClientRects().length && n.getBoundingClientRect().right > box.right + 1)
          .map((n) => n.outerHTML.slice(0, 80));
      });
      assert.deepEqual(over, [], `${what}: nothing runs past the drawer at ${width}`);
    };
    const tick = async (checked) => {
      await $('[data-ap-waiting] label span').click();
      await page.waitForFunction((want) => {
        const box = document.querySelector('[data-ap-include]');
        return box && box.checked === want && !box.disabled;
      }, checked);
    };
    // The page reads its workspace once; a change made on the fake server after that
    // is put into the page's copy, as a reload would.
    const absorb = () => page.evaluate((next) => {
      Object.assign(window.DeskV1Store.state().campaigns[0], { autopilot: next.autopilot });
    }, srv.v1());

    // ── the preview names each waiting post's files before anything is switched on ──
    await t.openBlock();
    await $('[data-ap-preview]').click();
    await $('[data-ap-goes]').waitFor();
    assert.match(await $('[data-ap-waiting]').innerText(), /With a picture: restore-points\.png[\s\S]*With a video: walkthrough\.mp4/);
    assert.match(await $('[data-ap-waits]').innerText(), /With a picture: restore-points\.png/);
    assert.doesNotMatch(await $('[data-ap-goes]').innerText(), /restore-points|walkthrough/, 'left out, so not listed as going out');
    await tick(true);
    assert.match(await $('[data-ap-goes]').innerText(), /With a picture: restore-points\.png[\s\S]*With a video: walkthrough\.mp4/);
    await fits('preview');
    await shot(page, `autopilot-media-preview_${width}`, $('[data-ap-goes] [data-ap-row-files]').first());

    // ── the confirm step says files are included ──
    await $('[data-ap-activate]').click();
    await sheet.waitFor();
    assert.match(await sheet.locator('[data-ap-confirm-files]').innerText(), /pictures and video go out with it, including posts drafted from now on/);
    assert.match(await sheet.locator('[data-ap-confirm-files-go]').innerText(), /restore-points\.png, walkthrough\.mp4/);
    assert.equal(await sheet.locator('[data-ap-confirm-files-wait]').count(), 0);
    await shot(page, `autopilot-media-confirm_${width}`);
    await sheet.locator('[data-confirm-accept]').click();
    await t.passcode();
    await $('[data-ap-state="on"]').waitFor();
    await page.waitForFunction(() => document.querySelectorAll('[data-ap-next] [data-ap-row-files]').length === 2);
    assert.equal(await $('[data-ap-text-only]').count(), 0);
    await fits('on');
    await shot(page, `autopilot-media-on_${width}`, $('[data-ap-next]'));

    // ── switched on when Autopilot sent text only ──
    delete srv.camp.approved.autopilot.files;
    await absorb();
    await t.home();
    await t.openBlock();
    await $('[data-ap-text-only]').waitFor();
    assert.match(await $('[data-ap-text-only]').innerText(), /sent text only[\s\S]*Turn it off and on again/);
    await fits('text only');
    await shot(page, `autopilot-media-text-only_${width}`, $('[data-ap-text-only]'));
    await t.home();
    await calendar.locator('[data-home-filter="review"]').click();
    const card = calendar.locator('[data-rq-card="covered-v"]');
    await card.waitFor();
    assert.match(await card.locator('[data-rq-held]').textContent(), /only sent text\. Turn it off and on again/);

    // ── Pictures and video unticked for the account ──
    srv.camp.approved.autopilot.files = {};
    srv.workspace.accounts.find((a) => a.id === 'ch-x-ron').mediaOff = true;
    await absorb();
    await t.openBlock();
    await t.home();
    await calendar.locator('[data-home-filter="review"]').click();
    await page.waitForFunction(() => /Turn on Pictures and video/.test(
      document.querySelector('[data-rq-card="covered-v"] [data-rq-held]')?.textContent || ''));
    await shot(page, `autopilot-media-review_${width}`, card.locator('[data-rq-held]'));

    assert.deepEqual(errors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e)), [], 'no page errors');
    console.log(`  ok ${width}`);
  } finally {
    await t.context.close();
  }
}

await run({ width: 1440, height: 900 });
await run({ width: 390, height: 844 });
console.log(`desk-v1-autopilot-media: PASS (1440 and 390; fake server only${shots ? `; ${shots} screenshots` : ''})`);
