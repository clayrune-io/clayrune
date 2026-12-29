#!/usr/bin/env node
import { readFileSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';
import { rememberSplitId, splitLineIds, withSplitIds } from '../../static/js/split-send.js';

const here = dirname(fileURLToPath(import.meta.url));
// The VM records rendered lines without a browser. Split-send UI covers the DOM.
const source = readFileSync(resolve(here, '..', '..', 'static', 'js', 'resume-preview.js'), 'utf8')
  .replace(/^import .*;$/gm, '');
const rendered = {};
let echoRemoved = false;
const context = vm.createContext({
  window: {}, console, setTimeout, clearTimeout,
  deferChatRefresh: () => false,
  clearTierFallback: () => {}, restoreTierFallback: () => {}, showTierFallback: () => false,
  agentServerLines: {}, agentLogEpoch: {}, agentOutputBuffers: {}, agentOutputTimestamps: {},
  resetRolloverLoads: () => {}, _isGenerating: () => false,
  document: { getElementById: id => id === 'agent-output-poll-first'
    ? { querySelector: () => ({ remove: () => { echoRemoved = true; } }) } : null },
  appendAgentLine: (sid, line, ts, tagTs, id) => (rendered[sid] ||= []).push([line, id]),
  rememberSplitId, splitLineIds, withSplitIds,
  conversationsCache: {}, agentLogCache: {}, pendingResumeId: {},
  pendingResumeProvider: {}, pendingResumeMcSessionId: {}, allProjects: [],
  getProjectSessions: () => [], _getProviderCaps: () => ({}),
  esc: value => String(value ?? ''),
});
vm.runInContext(source, context, { filename: 'resume-preview.js' });
context._repaintAgentOutput = sid => {
  const lines = context.agentOutputBuffers[sid];
  rendered[sid] = lines.map((line, i) => [line, splitLineIds(lines)[i]]);
};

const claim = context.window._claimAgentOutputEvent;
const advance = context.window._advanceAgentServerCursor;
const apply = context.window.applyAgentLogSnapshot;
const cursor = sid => context.agentServerLines[sid] || 0;
const setCursor = (sid, value) => { context.agentServerLines[sid] = Number(value); };
const check = (condition, message) => { if (!condition) throw new Error(message); };

// Reconciliation won the race and already rendered line 2.  Its delayed SSE
// event must be ignored rather than appended a second time.
setCursor('reconcile-first', 2);
let result = claim('reconcile-first', { type: 'output', text: 'same', line_index: 2 });
check(!result.accepted && !result.gap, 'late reconciled SSE event was not rejected');
check(cursor('reconcile-first') === 2, 'duplicate changed the authoritative cursor');

// SSE won the race.  Advancing to the exact server position means the later
// status reconciliation sees an in-sync cursor and appends nothing.
setCursor('sse-first', 1);
result = claim('sse-first', { type: 'output', text: 'same', line_index: 2 });
check(result.accepted && cursor('sse-first') === 2, 'ordered SSE event did not advance exactly');

// A status request started before that SSE may resolve afterward with a stale
// count. It must not rewind the cursor and make reconnect replay line 2.
advance('sse-first', 1);
check(cursor('sse-first') === 2, 'stale status response rewound the SSE cursor');

// Equal text at different positions is legitimate and must not be text-deduped.
result = claim('sse-first', { type: 'output', text: 'same', line_index: 3 });
check(result.accepted && cursor('sse-first') === 3, 'legitimate repeated text was rejected');

// A forward jump is withheld so reconciliation can recover the missing slice.
result = claim('gap', { type: 'output', text: 'later', line_index: 4 });
check(!result.accepted && result.gap && cursor('gap') === 0, 'forward gap skipped server history');

// Rolling upgrade compatibility: old servers omit line_index.
result = claim('legacy', { type: 'output', text: 'old server' });
check(result.accepted && cursor('legacy') === 1, 'unindexed legacy event was rejected');

// An active SSE may lag behind a status poll. The poll must render the line
// it claims, with its split identity, before the stream drops its copy.
const prompt = '> Ron: waiting';
apply('poll-first', { log_lines: ['start'], log_cursor: 1, log_epoch: 0 }, 'status-poll');
apply('poll-first', { log_lines: ['start', prompt], log_cursor: 2, log_epoch: 0,
  split_message_ids: { 1: 'waiting-id' } }, 'status-poll');
check(rendered['poll-first'][1]?.[1] === 'waiting-id' && echoRemoved,
  'poll claimed a prompt without rendering its split identity and clearing the echo');
check(!claim('poll-first', { type: 'output', line_index: 2, log_epoch: 0 }).accepted,
  'stream appended a prompt the poll already rendered');

// Apply a shifted log (including a hidden raw position) in either arrival
// order. Old status and output cannot reintroduce the pre-rebuild history.
const old = { log_lines: ['start', prompt], log_cursor: 2, log_epoch: 0 };
const shifted = { log_lines: ['recovered first', 'start', prompt], log_cursor: 4, log_epoch: 1,
  log_line_indices: [2, 3, 4], split_message_ids: { 2: 'waiting-id' } };
for (const [first, second] of [['stream-reset', 'status-poll'], ['status-poll', 'stream-reset']]) {
  const sid = `rebuild-${first}`;
  apply(sid, old, 'status-poll');
  apply(sid, shifted, first);
  const firstPaint = rendered[sid];
  apply(sid, shifted, second);
  apply(sid, old, 'status-poll');
  check(rendered[sid] === firstPaint && firstPaint.length === 3 && firstPaint[2][1] === 'waiting-id',
    'rebuild should render the shifted log once');
  check(!claim(sid, { type: 'output', log_epoch: 0, line_index: 5 }).accepted,
    'old stream advanced the rebuilt cursor');
  check(cursor(sid) === 4, 'visible lines were mistaken for raw stream positions');
  apply(sid, { ...shifted, log_lines: [...shifted.log_lines, 'next'], log_cursor: 5,
    log_line_indices: [2, 3, 4, 5] }, 'reconcile');
  check(rendered[sid][3]?.[0] === 'next' && cursor(sid) === 5,
    'reconciliation after a filtered marker lost the next line');
  apply(sid, { log_lines: ['fork'], log_cursor: 1, log_epoch: 2 }, 'stream-reset');
  check(rendered[sid][0]?.[0] === 'recovered first' && rendered[sid][4]?.[0] === 'fork' && cursor(sid) === 1,
    'a shorter fork erased the displayed history or kept the old cursor');
}

apply('no-prompt-rebuild', old, 'status-poll');
apply('no-prompt-rebuild', { log_lines: ['earlier', 'answer', 'next'], log_cursor: 3,
  log_epoch: 1, task: 'old task' }, 'status-poll');
check(rendered['no-prompt-rebuild'].map(([line]) => line).join(',') === 'earlier,answer,next',
  'status added a synthetic prompt to a live rebuild');

console.log('PASS agent stream dedupe: polling, shifted log snapshots and indexed SSE');
