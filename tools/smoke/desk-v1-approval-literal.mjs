#!/usr/bin/env node
// Every screen with a control that approves post text shows that text character
// for character before the control is pressed. One row per screen in SURFACES,
// each run with bodies that formatting is known to eat. A new approve control gets
// a row here. Live mode against a fake server; nothing reaches a real workspace.
//
//   node desk-v1-approval-literal.mjs [part of a row or body name]
import assert from 'node:assert/strict';
import { desk, passcode } from './_desk-approval-harness.mjs';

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
// its lines and spaces; else what is wrong.
const reading = (page, root, text) => page.evaluate(([selector, wanted]) => {
  const holds = (el) => el.textContent.includes(wanted);
  const found = [...document.querySelectorAll(`${selector}, ${selector} *`)]
    .filter((el) => holds(el) && ![...el.children].some(holds));
  if (!found.length) return 'the text is not on the screen';
  const readable = (el) => {
    if (!el.checkVisibility() || !el.getClientRects().length) return false;
    for (let node = el; node && node !== document.body; node = node.parentElement) {
      const style = getComputedStyle(node);
      if (/hidden|clip/.test(style.overflowY) && node.scrollHeight > node.clientHeight + 1) return false;
    }
    return true;
  };
  if (!found.some(readable)) return 'the text is clipped or hidden';
  const spaced = /\n| {2}/.test(wanted);
  if (spaced && !found.some((el) => readable(el) && ['pre', 'pre-wrap', 'break-spaces'].includes(getComputedStyle(el).whiteSpace))) {
    return 'its lines and spaces are collapsed';
  }
  return '';
}, [root, text]);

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
  await shows(page, '.desk-v1-review', text);
  await filmDrawn(page);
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
      await shows(page, '.desk-v1-review', text);
      await approve.click();
      await approvedOnce(page, fake, text);
    },
  },
  'Review screen, Publish now': {
    setup: (body) => say('one', body),
    async run(page, fake, text) {
      await review(page, 'one-v');
      await page.locator('[data-more-btn]').click();
      await shows(page, '.desk-v1-review', text);
      await page.locator('[data-publish-now]').click();
      await approvedOnce(page, fake, text);
    },
  },
  'Video review, film': {
    setup: (body) => say('film', body, { kind: 'video', assets: [{ ...film }] }),
    run: filmReview,
  },
  'Video review, Studio render only': {
    setup: (body) => (fake) => only(fake, 'film', (row) => {
      Object.assign(row, { body, kind: 'video', assets: [], render: { jobId: 'job-1', status: 'ready', revision: 1 } });
      row.versions[0].revision = 1;
    }),
    async run(page, fake, text) {
      const approve = await review(page, 'film-v');
      await shows(page, '.desk-v1-review', text);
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
    await shows(page, '[data-literal-body]', typed);
    await approve.click();
    await approvedOnce(page, fake, typed);
    assert.equal(fake.find('one').versions[0].body, typed);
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
