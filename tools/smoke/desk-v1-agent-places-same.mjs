#!/usr/bin/env node
// Which saved turn is the failed message's own: the production `same` of
// static/js/desk-v1-agent-places.js, run on plain objects (no browser).
// A new message from another place must never count as the failed one, so Retry stays.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const root = fileURLToPath(new URL('../../', import.meta.url));
const sandbox = { window: {}, console };
vm.runInNewContext(readFileSync(resolve(root, 'static/js/desk-v1-agent-places.js'), 'utf8'), sandbox);
const { same } = sandbox.window.DeskV1AgentPlaces;

const campaign = { surface: 'campaign', campaign_id: 'c1', piece_id: null };
assert.equal(same({ ...campaign, drawer: true }, campaign), false, 'drawer vs Engagement, same campaign');
assert.equal(same(campaign, { ...campaign, drawer: true }), false);
assert.equal(same({ ...campaign, drawer: true }, { ...campaign, drawer: true }), true, 'drawer vs drawer');
assert.equal(same(campaign, { ...campaign }), true);
assert.equal(same({ ...campaign, scene: 1 }, { ...campaign, scene: 2 }), false, 'scene still counts');
assert.equal(same({ ...campaign, tab: 'a' }, { ...campaign, tab: 'b' }), false, 'tab still counts');
console.log('PASS places.same tells the drawer from the same campaign elsewhere');
