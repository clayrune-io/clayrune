// ── Background jobs on the Floor figure and the project tile (MC-1236) ───────
// Both surfaces are string-built and rewritten by their own polls, so this
// returns markup from the job cache. The shape, the classes and the remembered
// open/closed toggle are the Floor's test-flow line (test-run-floor.js).
//
// A finished job stays for the server's `recent` window with how it ended.
// On the Floor a job that a test flow shows gets no line of its own; a project
// tile has no flow line, so there its job line is the one place it appears.

import * as jobs from './background-jobs-data.js';
import { verdictText } from './background-job-row.js';
import './test-run-floor.js';                    // toggleFloorTestFlow, .fl-flow
import { duration, isExpanded } from './thin-row.js';

const SHOWN = 3;
const escape = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[c]));

function line(job, place) {
  const key = `${place}|job:${job.job_id}`, open = isExpanded(key);
  const verdict = verdictText(job);
  const time = duration(jobs.elapsed(job));
  const bad = job.state === 'failed' || job.state === 'timeout' ? ' fl-test-alert' : '';
  const detail = [
    `<code class="bg-line-command">${escape(job.command)}</code>`,
    `<span class="fl-flow-line">${escape(job.outcome)}</span>`,
    `<span>Started ${escape(new Date(job.started_at * 1000).toLocaleTimeString())}</span>`,
    `<span><span data-bg-time="${escape(job.job_id)}">${escape(time)}</span> elapsed</span>`,
    `<span class="fl-flow-line">Log: ${escape(job.log_path || 'not recorded')}</span>`,
  ].join('');
  return `<div class="fl-flow bg-line" data-job-id="${escape(job.job_id)}" data-state="${escape(job.state)}">
    <button type="button" class="fl-flow-toggle" data-flow-key="${escape(key)}" aria-expanded="${open}"
      aria-label="Background job ${escape(job.short)}: ${escape(verdict)}"
      onpointerdown="event.stopPropagation()" onclick="event.stopPropagation();toggleFloorTestFlow(this)"
    ><span class="bg-line-name">${escape(job.short)}</span><span data-bg-time="${escape(job.job_id)}">${escape(time)}</span><span class="fl-flow-mark${bad}">${escape(verdict)}</span></button>
    <div class="fl-flow-body"${open ? '' : ' hidden'}>${detail}</div></div>`;
}

function lines(rows, place) {
  if (!rows.length) return '';
  // Running first, then the newest.
  rows.sort((a, b) => (a.state !== 'running') - (b.state !== 'running') || b.started_at - a.started_at);
  const more = rows.length > SHOWN ? `<span>+${rows.length - SHOWN} more background jobs</span>` : '';
  return `<div class="fl-test bg-lines">${rows.slice(0, SHOWN).map((j) => line(j, place)).join('')}${more}</div>`;
}

/** `figure` is one Floor figure from /api/floor. */
export function floorJobsHTML(figure) {
  const flows = figure.test_runs?.flows || [];
  const mine = (j) => j.session_id === figure.session_id && j.recent;
  return lines([
    ...jobs.all().filter(mine),
    // Between two parts of a suite the Floor draws no flow: the job stands in.
    ...jobs.allCovered().filter((j) => mine(j) && j.state === 'running'
      && !flows.some((f) => f.job_id === j.job_id)),
  ], 'floor');
}

export const tileJobsHTML = (projectId) =>
  lines([...jobs.all(), ...jobs.allCovered()].filter((j) => j.project_id === projectId && j.recent), 'tile');

const tileSignature = (projectId) =>
  [...jobs.all(), ...jobs.allCovered()].filter((j) => j.project_id === projectId && j.recent)
    .map((j) => `${j.job_id}:${j.state}`).sort().join(',');

/** The tile's slot, filled from whatever is cached when the tile is built. */
export const tileJobsSlot = (projectId) =>
  `<div class="bg-tile" data-bg-tile="${escape(projectId)}" data-sig="${escape(tileSignature(projectId))}">${tileJobsHTML(projectId)}</div>`;

// Between rebuilds: swap a tile's lines only when what they list changes (a
// rewrite under the pointer would swallow the tap), otherwise move the clocks.
function repaint() {
  for (const slot of document.querySelectorAll('[data-bg-tile]')) {
    const sig = tileSignature(slot.dataset.bgTile);
    if (slot.dataset.sig === sig) continue;
    slot.dataset.sig = sig;
    slot.innerHTML = tileJobsHTML(slot.dataset.bgTile);
  }
  const now = new Map([...jobs.all(), ...jobs.allCovered()].map((j) => [j.job_id, j]));
  for (const node of document.querySelectorAll('[data-bg-time]')) {
    const job = now.get(node.dataset.bgTime);
    if (job) node.textContent = duration(jobs.elapsed(job));
  }
}

jobs.subscribe(repaint);
setInterval(() => { if (document.visibilityState !== 'hidden') repaint(); }, 1000);
window.backgroundJobTileSlot = tileJobsSlot;
