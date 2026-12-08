// ── One background job as one row (MC-1236) ─────────────────────────────────
// `<background-job-row>`: one thin line until tapped, then the full command, the
// start time, the time spent, how it ended and where the log is. Same shape and
// classes as the test-flow row (thin-row.js, css/test-run-flow-row.css). Draws
// a row from mc/job_view.py; every dynamic string goes in as textContent. It
// updates in place, so focus survives the poll. Showing only: no controls.

import { applyThinView, bindThinToggle, duration, el } from './thin-row.js';

const VERDICTS = { running: 'Running', finished: 'Finished', failed: 'Failed', timeout: 'Timed out' };
const TONES = { running: 'run', finished: 'ok', failed: 'bad', timeout: 'bad' };

export function verdictText(job) {
  const word = VERDICTS[job.state] || 'Status unknown';
  return job.state === 'failed' && job.exit_code != null ? `${word} (exit ${job.exit_code})` : word;
}

function fact(list, label) {
  const dd = el('dd', 'bjr-value');
  list.append(el('dt', 'bjr-label', label), dd);
  return dd;
}

function build(root, jobId) {
  const toggle = el('button', 'trf-toggle');
  toggle.type = 'button';
  const kicker = el('span', 'trf-kicker', 'Background job');
  const title = el('span', 'trf-title');
  const short = el('span', 'bjr-short');
  const time = el('span', 'bjr-time');
  const verdict = el('span', 'trf-verdict');
  const chevron = el('span', 'trf-chevron');
  chevron.setAttribute('aria-hidden', 'true');
  toggle.append(kicker, title, short, time, verdict, chevron);

  const body = el('div', 'trf-body');
  const command = el('code', 'bjr-command');
  const facts = el('dl', 'bjr-facts');
  const outcome = fact(facts, 'State');
  const started = fact(facts, 'Started');
  const spent = fact(facts, 'Elapsed');
  const log = fact(facts, 'Log');
  const note = el('div', 'trf-note', 'Updates are delayed; showing the last known state.');
  body.append(command, facts, note);
  root.replaceChildren(toggle, body);

  // One key per job, so the choice follows it from the strip into the thread.
  const dom = { root, key: `job|${jobId}`, toggle, body, chevron, title, short, time, verdict,
                command, outcome, started, spent, log, note };
  bindThinToggle(dom);
  return dom;
}

const set = (node, text) => { if (node.textContent !== text) node.textContent = text; };

function paint(root, job, seconds, status) {
  if (!root._bjr) root._bjr = build(root, job.job_id);
  const d = root._bjr;
  const time = duration(seconds);
  const verdict = verdictText(job);
  root.dataset.jobId = job.job_id;
  root.dataset.state = job.state;
  root.dataset.tone = TONES[job.state] || 'warn';
  set(d.title, job.short);
  set(d.short, job.short);
  set(d.time, time);
  set(d.verdict, verdict);
  set(d.command, job.command);
  set(d.outcome, job.outcome);
  set(d.started, new Date(job.started_at * 1000).toLocaleString());
  set(d.spent, time);
  set(d.log, job.log_path || 'not recorded');
  d.note.hidden = !(status === 'stale' && job.state === 'running');
  d.toggle.setAttribute('aria-label', `Background job ${job.short}: ${verdict}, ${time}`);
  applyThinView(d);
}

if (!customElements.get('background-job-row')) {
  customElements.define('background-job-row', class extends HTMLElement {
    show(job, seconds, status) { paint(this, job, seconds, status); }
  });
}
