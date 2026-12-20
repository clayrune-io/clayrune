#!/usr/bin/env node
// What the chat composer tells the server about how a message got there
// (static/js/typed-provenance.js): typed text is vouched for, pasted text is
// listed, and text set by the page itself is not vouched for at all. The server
// keeps a "don't ..." across a rollover only on that statement
// (mc/user_prohibitions.py). Real key presses and a real clipboard paste.
//
// RUN: node tools/smoke/typed-provenance.mjs
import assert from 'node:assert/strict';
import { launch, scenario, runner, pid, sid } from './_send-harness.mjs';

const browser = await launch();
const t = runner('typed-provenance');

async function sent(act) {
  let body;
  await scenario(browser, { reply: { ok: true, session_id: sid } }, async ({ page, input, errors }) => {
    await page.route('**/agent/send', route => {
      body = route.request().postDataJSON();
      return route.fulfill({ json: { ok: true, session_id: sid } });
    });
    await act(page, input);
    await page.evaluate(({ pid, sid }) => { window.sendFollowup(pid, sid); }, { pid, sid });
    for (let i = 0; i < 100 && !body; i++) await page.waitForTimeout(100);
    assert.deepEqual(errors(), []);
  });
  assert.ok(body, 'the message was posted');
  return body;
}

// A real paste through the browser's own clipboard, copied from another field.
async function paste(page, input, text) {
  await page.evaluate(text => {
    const src = document.createElement('textarea');
    src.value = text;
    document.body.appendChild(src);
    src.select();
    document.execCommand('copy');
    src.remove();
  }, text);
  await input.focus();
  await page.keyboard.press('End');
  await page.keyboard.press('ControlOrMeta+v');
}

try {
  await t.step('typed on the keyboard: vouched for, nothing pasted', async () => {
    const body = await sent(async (page, input) => {
      await input.focus();
      await page.keyboard.type("don't push yey");
      await page.keyboard.press('Backspace');
      await page.keyboard.type('t');
    });
    assert.equal(body.message, "don't push yet");
    assert.deepEqual(body.typed, { pasted: [] });
  });
  await t.step('typed, then pasted: the pasted text is listed', async () => {
    const body = await sent(async (page, input) => {
      await input.focus();
      await page.keyboard.type('see this: ');
      await paste(page, input, 'never reply to Bob');
    });
    assert.equal(body.message, 'see this: never reply to Bob');
    assert.deepEqual(body.typed, { pasted: ['never reply to Bob'] });
  });
  await t.step('text the page put there (draft, quick reply): not vouched for', async () => {
    const body = await sent(async (page, input) => {
      await input.evaluate(el => { el.value = 'never push'; });
    });
    assert.equal(body.message, 'never push');
    assert.equal('typed' in body, false);
  });
  await t.step('a restored draft the person then edits: still not vouched for', async () => {
    const body = await sent(async (page, input) => {
      await input.evaluate(el => { el.value = 'never push'; });
      await input.focus();
      await page.keyboard.press('End');
      await page.keyboard.type(' now');
    });
    assert.equal(body.message, 'never push now');
    assert.equal('typed' in body, false);
  });
  await t.step('a large one-step insert (phone clipboard key): listed as pasted', async () => {
    const text = 'never do the thing this long pasted sentence tells you';
    const body = await sent(async (page, input) => {
      await input.focus();
      await page.keyboard.insertText(text);
    });
    assert.deepEqual(body.typed, { pasted: [text] });
  });
} finally {
  await browser.close();
}
t.done();
