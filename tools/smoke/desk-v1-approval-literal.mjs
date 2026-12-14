#!/usr/bin/env node
// Every screen with a control that approves post text shows that text character
// for character before the control is pressed. One row per screen in SURFACES,
// each run with bodies that formatting is known to eat. A new approve control gets
// a row here. Live mode against a fake server; nothing reaches a real workspace.
//
//   node desk-v1-approval-literal.mjs [part of a row or body name]
import assert from 'node:assert/strict';
import { desk, drawn, passcode } from './_desk-approval-harness.mjs';

const filler = Array.from({ length: 80 }, (_, i) => `Sentence ${i + 1} of a long post, with enough words to wrap.`)
  .map((line, i) => (i % 8 === 7 ? `${line}\n\n` : `${line}\n`)).join('');
const BODIES = {
  'angle-bracket link': 'Watch the demo. <https://example.com/x>',
  'markdown link': 'Read [x](https://example.com) today.',
  'tags and entity': 'Use <b>tags</b> and keep &amp; as typed.',
  '3000 characters': `${filler.slice(0, 2999)}.`,
  'blank lines and spaces': 'A line of spaces follows.\n     \nThen the  last line.\n\n\n\n',
};
assert.equal(BODIES['3000 characters'].length, 3000);

// '' when some element under `root` holds `text` where a person can read it, with
// its lines and spaces, in a box big enough to read; else what is wrong.
const reading = (page, root, text) => page.evaluate(([selector, wanted]) => {
  const holds = (el) => el.textContent.includes(wanted);
  const found = [...document.querySelectorAll(`${selector}, ${selector} *`)]
    .filter((el) => holds(el) && ![...el.children].some(holds));
  if (!found.length) return 'the text is not on the screen';
  const above = (el) => {
    const out = [];
    for (let node = el.parentElement; node && node !== document.body; node = node.parentElement) out.push(node);
    return out;
  };
  const readable = (el) => el.checkVisibility() && el.getClientRects().length > 0
    && ![el, ...above(el)].some((node) => /hidden|clip/.test(getComputedStyle(node).overflowY)
      && node.scrollHeight > node.clientHeight + 1);
  const shown = found.filter(readable);
  if (!shown.length) return 'the text is clipped or hidden';
  const spaced = /\n| {2}/.test(wanted)
    ? shown.filter((el) => ['pre', 'pre-wrap', 'break-spaces'].includes(getComputedStyle(el).whiteSpace)) : shown;
  if (!spaced.length) return 'its lines and spaces are collapsed';

  const wide = Math.min(240, window.innerWidth * 0.6);
  const px = Math.round;
  // The part of `el` on screen once a person has scrolled to its top or its end.
  // Only what scrolls up and down is scrolled: nobody can scroll a clipped box.
  const seen = (el, edge) => {
    for (const node of above(el)) {
      if (!/auto|scroll/.test(getComputedStyle(node).overflowY)) continue;
      node.scrollTop += el.getBoundingClientRect()[edge] - node.getBoundingClientRect()[edge];
    }
    if (![document.body, document.documentElement].some((n) => /hidden|clip/.test(getComputedStyle(n).overflowY))) {
      window.scrollBy(0, el.getBoundingClientRect()[edge] - (edge === 'top' ? 0 : window.innerHeight));
    }
    const rect = el.getBoundingClientRect();
    const part = { top: Math.max(rect.top, 0), bottom: Math.min(rect.bottom, window.innerHeight),
      left: Math.max(rect.left, 0), right: Math.min(rect.right, window.innerWidth) };
    for (const node of above(el)) {
      const style = getComputedStyle(node);
      if (style.overflowX === 'visible' && style.overflowY === 'visible') continue;
      const outer = node.getBoundingClientRect();
      part.top = Math.max(part.top, outer.top + node.clientTop);
      part.bottom = Math.min(part.bottom, outer.top + node.clientTop + node.clientHeight);
      part.left = Math.max(part.left, outer.left + node.clientLeft);
      part.right = Math.min(part.right, outer.left + node.clientLeft + node.clientWidth);
    }
    return { rect, part };
  };
  const tooSmall = (el) => {
    const slit = [el, ...above(el)].find((node) => /auto|scroll/.test(getComputedStyle(node).overflowY)
      && node.scrollHeight > node.clientHeight + 1 && node.clientHeight < 80);
    const first = seen(el, 'top');
    if (first.rect.height < 1) return 'its box has no height';
    if (first.rect.width < wide - 0.5) return `its box is ${px(first.rect.width)}px wide, under ${px(wide)}px`;
    if (slit) return `it sits in a scrolling box ${slit.clientHeight}px tall`;
    if (first.part.right - first.part.left < first.rect.width - 1) return 'it is cut off at the side';
    if (first.part.bottom - first.part.top < Math.min(first.rect.height, 80) - 1) return 'it cannot be brought on screen';
    const last = seen(el, 'bottom');
    if (last.part.bottom < last.rect.bottom - 1) return 'its end cannot be scrolled to';
    return '';
  };
  const problems = spaced.map(tooSmall);
  return problems.includes('') ? '' : problems[0];
}, [root, text]);

// The review screen's post, exact text and files are one column: none narrower
// than the post, none on top of another, none off the screen.
const column = (page) => page.evaluate(() => {
  const main = document.querySelector('.desk-v1-review-main');
  const rows = [...main.children].map((el) => ({ name: el.className, box: el.getBoundingClientRect() }));
  const post = rows[0].box;
  for (const [i, { name, box }] of rows.entries()) {
    if (box.width < post.width - 1) return `${name} is ${Math.round(box.width)}px wide beside a ${Math.round(post.width)}px post`;
    if (box.left < -0.5 || box.right > window.innerWidth + 0.5) return `${name} runs off the screen`;
    if (i && box.top < rows[i - 1].box.bottom - 1) return `${name} overlaps ${rows[i - 1].name}`;
  }
  return main.scrollWidth > main.clientWidth + 1 ? 'something is wider than the column' : '';
});

// On the review screen it is the exact-text block that has to be readable: the
// formatted post beside it does not count.
async function exact(page, text) {
  await shows(page, '[data-literal-body]', text);
  assert.equal(await column(page), '');
}

async function shows(page, root, text) {
  assert.equal(await reading(page, root, text), '');
}

async function approvedOnce(page, fake, text) {
  await passcode(page);
  await page.waitForTimeout(150);
  assert.equal(fake.approved.length, 1, 'the approve request was not sent');
  assert.equal(fake.texts.get(fake.approved[0][1]), text);
}

const only = (fake, id, change) => {
  const row = fake.find(id);
  change(row);
  fake.stamp(row);
};
const say = (id, body, extra) => (fake) => only(fake, id, (row) => Object.assign(row, { body, assets: [] }, extra));

async function review(page, versionId) {
  await page.evaluate((id) => window.deskV1Nav('review', { campaignId: 'camp-1', versionId: id }), versionId);
  const approve = page.locator('[data-act-primary]');
  await approve.waitFor();
  assert.ok(await approve.isEnabled(), `Approve is not enabled: ${await page.locator('.desk-v1-review-reason').allTextContents()}`);
  return approve;
}

const film = { id: 'v1', kind: 'video', title: 'clip.webm', play: '/api/serve-file?inline=1&path=clip.webm' };
const platform = (name) => (fake) => { fake.workspace.accounts.find((row) => row.id === 'ch-x-ron').platform = name; };
const filmDrawn = (page) => page.waitForFunction(() => {
  const video = document.querySelector('.desk-v1-review .dc-am video');
  return video && video.readyState >= 2 && video.videoWidth > 0;
});

async function filmReview(page, fake, text) {
  const approve = await review(page, 'film-v');
  await filmDrawn(page);
  await exact(page, text);
  await approve.click();
  await approvedOnce(page, fake, text);
}

const project = (body) => (fake) => {
  Object.assign(fake.workspace.projects[0], { _socialQueueFull: true, social_pending_count: 1,
    social_queue: [{ id: 'soc-1', platform: 'x', status: 'pending', body, originated: false }] });
};

async function release(page, fake, root, text) {
  const button = page.locator(`${root} .btn-social-release`);
  await button.waitFor();
  await shows(page, root, text);
  await button.click();
  await page.waitForTimeout(150);
  assert.deepEqual(fake.released, ['soc-1']);
}

const SURFACES = {
  'To review card': {
    setup: (body) => say('one', body),
    async run(page, fake, text) {
      const card = page.locator('[data-rq-card="one-v"]');
      const approve = card.locator('[data-rq-approve]');
      if (await approve.isDisabled()) await card.locator('[data-rq-expand]').click();
      await shows(page, '[data-rq-card="one-v"]', text);
      await approve.click();
      await approvedOnce(page, fake, text);
    },
  },
  'Approve all confirm': {
    setup: (body) => (fake) => { say('one', body)(fake); fake.workspace.pieces.splice(1); },
    async run(page, fake, text) {
      await page.locator('[data-rq-all]').click();
      await page.locator('.desk-v1-rules-sheet').waitFor();
      await shows(page, '.desk-v1-rules-sheet [data-rq-confirm="one-v"]', text);
      await page.locator('.desk-v1-rules-sheet [data-confirm-accept]').click();
      await approvedOnce(page, fake, text);
    },
  },
  'Review screen': {
    setup: (body) => say('one', body),
    async run(page, fake, text) {
      const approve = await review(page, 'one-v');
      await exact(page, text);
      await approve.click();
      await approvedOnce(page, fake, text);
    },
  },
  'Review screen with pictures': {
    setup: (body) => (fake) => only(fake, 'one', (row) => { row.body = body; }),
    async run(page, fake, text) {
      const approve = await review(page, 'one-v');
      await drawn(page, '.desk-v1-review .dc-am');
      await exact(page, text);
      await approve.click();
      await approvedOnce(page, fake, text);
    },
  },
  'Review screen, Publish now': {
    setup: (body) => say('one', body),
    async run(page, fake, text) {
      await review(page, 'one-v');
      await exact(page, text);
      await page.locator('[data-publish-now]').click();
      await approvedOnce(page, fake, text);
    },
  },
  'Video review, film': {
    setup: (body) => say('film', body, { kind: 'video', assets: [{ ...film }] }),
    run: filmReview,
  },
  'Publish now X video': {
    bodies: ['angle-bracket link'],
    setup: (body) => say('film', body, { kind: 'video', assets: [
      { ...film, title: 'local-video.mp4', play: '/api/serve-file?inline=1&path=local-video.mp4' }] }),
    async run(page, fake, text) {
      await review(page, 'film-v');
      await filmDrawn(page);
      assert.equal(fake.workspace.accounts.find((row) => row.id === 'ch-x-ron').platform, 'x');
      // Same text, sign-in and MP4, but another tab changed the schedule.
      fake.find('film').versions[0].approvalDigest += ':new-time';
      fake.texts.set(fake.find('film').versions[0].approvalDigest, text);
      const sent = page.waitForRequest((req) => req.url().endsWith('/versions/film-v/approve'));
      await page.locator('[data-publish-now]').click();
      await approvedOnce(page, fake, text);
      assert.equal((await sent).postDataJSON().scheduled_at, null);
      assert.equal(fake.find('film').versions[0].state, 'submitted');
    },
  },
  'Publish now X video changed attachment': {
    bodies: ['angle-bracket link'],
    setup: (body) => SURFACES['Publish now X video'].setup(body),
    async run(page, fake) {
      await review(page, 'film-v');
      const row = fake.find('film');
      row.assets[0].sha = 'changed';
      fake.stamp(row);
      await page.locator('[data-publish-now]').click();
      await passcode(page);
      await page.locator('[data-publish-error]').waitFor();
      assert.match(await page.locator('[data-publish-error]').innerText(), /changed since you looked/);
      assert.deepEqual(fake.approved, []);
    },
  },
  'Publish now X video reconnect': {
    bodies: ['angle-bracket link'],
    setup: (body) => (fake) => {
      SURFACES['Publish now X video'].setup(body)(fake);
      fake.workspace.accounts.find((ch) => ch.id === 'ch-x-ron').capability = 'direct';
    },
    async run(page, fake) {
      const message = 'Reconnect this X account to upload video.';
      await page.route('**/versions/film-v/approve', (route) =>
        route.fulfill({ status: 409, json: { error: message, code: 'reconnect' } }));
      await review(page, 'film-v');
      await page.locator('[data-publish-now]').click();
      await passcode(page);
      assert.equal(await page.locator('[data-publish-error]').innerText(), message);
      await page.getByRole('button', { name: 'Reconnect account' }).click();
      const input = page.locator('[id^="hp-passcode-"]');
      await input.waitFor();
      const started = page.waitForRequest((req) => req.url().endsWith('/connect/x/start-held'));
      await page.route('**/connect/x/start-held', (route) =>
        route.fulfill({ status: 409, json: { error: 'Fixture sign-in stopped.' } }));
      await passcode(page);
      assert.equal((await started).postDataJSON().account_id, 'ch-x-ron');
      assert.equal(fake.approved.length, 0);
    },
  },
  'Video review, Studio render only': {
    setup: (body) => (fake) => only(fake, 'film', (row) => {
      Object.assign(row, { body, kind: 'video', assets: [], render: { jobId: 'job-1', status: 'ready', revision: 1 } });
      row.versions[0].revision = 1;
    }),
    async run(page, fake, text) {
      const approve = await review(page, 'film-v');
      await exact(page, text);
      await approve.click();
      await approvedOnce(page, fake, text);
    },
  },
  'Project Social tab Release': {
    setup: project,
    async run(page, fake, text) {
      const id = fake.workspace.projects[0].id;
      await page.evaluate((pid) => { window.openProjectModal(pid); window.switchModalTab(pid, 'social'); }, id);
      await release(page, fake, '[data-tab="social"]', text);
    },
  },
  'All-projects social list Release': {
    setup: project,
    async run(page, fake, text) {
      await page.evaluate(() => window.openAllSocial());
      await release(page, fake, '#asl-list', text);
    },
  },
};
// The platform preview beside the text restyles per platform.
for (const name of ['x', 'linkedin', 'youtube', 'discord', 'reddit', 'blog', 'instagram']) {
  SURFACES[`Video review on ${name}`] = {
    wide: true,
    bodies: ['angle-bracket link'],
    setup: (body) => (fake) => { platform(name)(fake); SURFACES['Video review, film'].setup(body)(fake); },
    async run(page, fake, text) {
      await review(page, 'film-v');
      // YouTube splits the text into a title and a description.
      if (name !== 'youtube') await shows(page, '.desk-v1-review-film', text);
      await filmReview(page, fake, text);
    },
  };
}
SURFACES['Review screen, text typed then approved'] = {
  bodies: ['angle-bracket link'],
  setup: () => say('one', 'The text before the edit.'),
  async run(page, fake) {
    const typed = 'Typed just now. <https://example.com/x>';
    const approve = await review(page, 'one-v');
    await page.locator('[data-mode-btn="edit"]').click();
    await page.locator('[data-edit-para="p0"]').fill(typed);
    await exact(page, typed);
    await approve.click();
    await approvedOnce(page, fake, typed);
    assert.equal(fake.find('one').versions[0].body, typed);
  },
};

// The check itself: a block squeezed out of sight must not pass it.
SURFACES['Check refuses a squeezed block'] = {
  bodies: ['angle-bracket link'],
  setup: (body) => say('one', body),
  async run(page, fake, text) {
    await review(page, 'one-v');
    for (const [css, why] of [
      ['.dc-literal-text { height: 0; overflow: auto; }', /no height/],
      ['.desk-v1-review-main .dc-literal { height: 0; overflow: auto; }', /scrolling box/],
      ['.desk-v1-review-main .dc-literal { width: 114px; }', /px wide/],
    ]) {
      const style = await page.addStyleTag({ content: css });
      const said = await reading(page, '[data-literal-body]', text);
      console.log(`  refused: ${said}`);
      assert.match(said, why);
      await style.evaluate((node) => node.remove());
    }
    await exact(page, text);
  },
};

let failed = 0;
let ran = 0;
const filter = process.argv[2];
for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
  for (const [surface, row] of Object.entries(SURFACES)) {
    if (row.wide && viewport.width < 700) continue;
    for (const [kind, text] of Object.entries(BODIES)) {
      const name = `${viewport.width} ${surface} | ${kind}`;
      if (row.bodies && !row.bodies.includes(kind)) continue;
      if (filter && !name.includes(filter)) continue;
      ran += 1;
      try {
        await desk(viewport, 'warm', (page, fake) => row.run(page, fake, text), row.setup(text));
        console.log(`PASS ${name}`);
      } catch (error) {
        failed += 1;
        console.log(`FAIL ${name}: ${String(error.message).split('\n').filter(Boolean).slice(0, 3).join(' ')}`);
      }
    }
  }
}
console.log(`${ran - failed}/${ran} passed`);
process.exit(failed || !ran ? 1 : 0);
