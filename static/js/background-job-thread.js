// ── The line a background job leaves in its chat (MC-1236) ──────────────────
// The server appends `[background-job:<id>]` when a job starts (mc/job_anchor.py).
// This turns that line into the job's row. While the job runs the row is docked
// above the composer (background-strip.js sets `data-docked` here); when it ends
// it stays in the thread. A job that a test flow shows leaves this line empty.
//
// A marker typed into a reply can only show a job of this chat's own session.

import './background-job-row.js';

const MARKER_RE = /^\s*\[background-job:([0-9a-f]{32})\]\s*$/;

export function jobMarkerId(line) {
  const m = MARKER_RE.exec(typeof line === 'string' ? line : '');
  return m ? m[1] : null;
}

export const jobPlaceholderHTML = (id) =>
  (/^[0-9a-f]{32}$/.test(id) ? `<div class="background-job-mount" data-job-id="${id}"></div>` : '');

function sessionOf(mount) {
  const out = mount.closest('[id^="agent-output-"]');
  return out ? out.id.slice('agent-output-'.length) : '';
}

export function paintJobMount(mount) {
  const jobs = window.BackgroundJobs;
  if (!jobs) return;
  const id = mount.dataset.jobId;
  const job = jobs.get(id);
  if (!job || job.session_id !== sessionOf(mount)) {
    // Known a moment ago and gone from a good read: the server restarted.
    const lost = !job && mount._seen && jobs.state() === 'ok' && !jobs.isCovered(id);
    const text = lost ? 'Background job: no record of it since the server restarted.' : '';
    if (mount.textContent !== text || mount.firstElementChild) mount.textContent = text;
    delete mount.dataset.docked;
    return;
  }
  mount._seen = true;
  let row = mount.querySelector(':scope > background-job-row');
  if (!row) {
    row = document.createElement('background-job-row');
    row.className = 'test-run-card';
    mount.replaceChildren(row);
  }
  row.show(job, jobs.elapsed(job), jobs.state());
}

/** Live per-line path (appendAgentLine). True when the line was the marker. */
export function handleJobLine(sessionId, text, el) {
  const id = jobMarkerId(text);
  if (!id) return false;
  if (!el.querySelector(`.background-job-mount[data-job-id="${id}"]`)) {
    const mount = document.createElement('div');
    mount.className = 'background-job-mount';
    mount.dataset.jobId = id;
    el.appendChild(mount);
    // A job this new is not in the last read.
    window.BackgroundJobs?.refresh();
    paintJobMount(mount);
  }
  return true;
}

window.backgroundJobMarkerId = jobMarkerId;
window.backgroundJobPlaceholderHTML = jobPlaceholderHTML;
window._handleBackgroundJobLine = handleJobLine;
