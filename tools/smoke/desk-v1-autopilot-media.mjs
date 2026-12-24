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

const PICTURE = `data:image/svg+xml,${encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="64" height="48"><rect width="64" height="48" fill="#c96"/><circle cx="32" cy="24" r="14" fill="#fff"/></svg>')}`;

// Ten files on one post, with long names: the Confirm sheet's worst case.
const tenFiles = (ws) => {
  ws.campaigns[0].how.budget = { source: 'own', amount: 5 };
  ws.pieces.find((p) => p.id === 'covered').assets = Array.from({ length: 10 }, (_, i) => ({
    id: `as-${i}`, kind: i % 3 === 2 ? 'video' : 'image', src: i % 3 === 2 ? null : PICTURE,
    title: `agent_0123456789abcdef_screenshot-number-${i + 1}-with-a-long-file-name.${i % 3 === 2 ? 'mp4' : 'png'}`,
  }));
};

async function runTen({ width, height }) {
  const t = await boot({ width, height, mutate: tenFiles });
  try {
    const { page, errors, $, sheet } = t;
    await t.openBlock();
    await $('[data-ap-preview]').click();
    await $('[data-ap-goes]').waitFor();
    await $('[data-ap-waiting] label span').click();
    await page.waitForFunction(() => {
      const box = document.querySelector('[data-ap-include]');
      return box && box.checked && !box.disabled;
    });
    await $('[data-ap-activate]').click();
    await sheet.waitFor();
    const list = sheet.locator('ul.dc-ap-files');
    assert.equal(await list.locator('[data-ap-file]').count(), 10);
    const size = await list.evaluate((n) => ({ client: n.clientHeight, scroll: n.scrollHeight, wide: n.scrollWidth - n.clientWidth }));
    assert.ok(size.scroll > size.client, `the list scrolls at ${width}: ${JSON.stringify(size)}`);
    assert.ok(size.wide <= 0, `no sideways scroll at ${width}: ${JSON.stringify(size)}`);
    // Cancel and Confirm are on screen and are what a pointer would hit, unscrolled.
    for (const name of ['decline', 'accept']) {
      const reachable = await sheet.locator(`[data-confirm-${name}]`).evaluate((button) => {
        const r = button.getBoundingClientRect();
        return r.top >= 0 && r.bottom <= window.innerHeight
          && button.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
      });
      assert.ok(reachable, `${name} stays reachable at ${width}`);
    }
    await shot(page, `autopilot-media-confirm-ten_${width}`);
    await list.evaluate((n) => { n.scrollTop = n.scrollHeight; });
    await list.locator('[data-ap-file]').last().scrollIntoViewIfNeeded();
    assert.match(await list.locator('[data-ap-file]').last().innerText(), /screenshot-number-10-/);
    await shot(page, `autopilot-media-confirm-ten-end_${width}`);
    await sheet.locator('[data-confirm-decline]').click();
    assert.deepEqual(errors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e)), [], 'no page errors');
    console.log(`  ok ${width}, ten files`);
  } finally {
    await t.context.close();
  }
}

const withFiles = (ws) => {
  ws.campaigns[0].how.budget = { source: 'own', amount: 5 };
  const piece = (id) => ws.pieces.find((p) => p.id === id);
  piece('covered').assets = [{ id: 'as-1', kind: 'image', title: 'restore-points.png', src: PICTURE }];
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
    assert.match(await $('[data-ap-include-files]').innerText(), /Including them approves their pictures and video/);
    await tick(true);
    assert.match(await $('[data-ap-goes]').innerText(), /With a picture: restore-points\.png[\s\S]*With a video: walkthrough\.mp4/);
    await fits('preview');
    await shot(page, `autopilot-media-preview_${width}`, $('[data-ap-goes] [data-ap-row-files]').first());

    // ── the confirm step says files are included ──
    await $('[data-ap-activate]').click();
    await sheet.waitFor();
    assert.match(await sheet.locator('[data-ap-confirm-files]').innerText(), /New pictures or video wait for you once: only files you have approved go out by themselves/);
    assert.match(await sheet.locator('[data-ap-confirm-files-go]').innerText(), /approves these 2 files[\s\S]*restore-points\.png[\s\S]*walkthrough\.mp4/);
    assert.equal(await sheet.locator('[data-ap-file][data-kind="image"] .dc-ap-thumb img').count(), 1);
    assert.match(await sheet.locator('[data-ap-file][data-kind="video"] .dc-ap-thumb').innerText(), /▶/);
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
await runTen({ width: 1440, height: 900 });
await runTen({ width: 390, height: 844 });
console.log(`desk-v1-autopilot-media: PASS (1440 and 390; fake server only${shots ? `; ${shots} screenshots` : ''})`);
