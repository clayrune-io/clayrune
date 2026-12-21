# MC-1236: background work always shows

A server-owned job (`mc/agent_jobs.py`) shows for as long as it runs in three
places: the owning chat, the session's Floor figure and its project tile. It is
the same thin line as a test flow (`TEST_RUN_CARD.md`). Showing only: there are
no job controls.

## Where each part lives

| Part | File |
| --- | --- |
| Rows, shortened command, outcome words, which jobs a test flow covers | `mc/job_view.py` |
| `[background-job:<32 hex>]` line posted to the owning chat at job start | `mc/job_anchor.py` |
| `GET /api/background-jobs` (`jobs`, `covered`, `now`) | `mc/blueprints/job_view_routes.py` |
| What a chat is told about its running jobs after a rollover; `GET .../agent/<session>/job` | `mc/open_job_note.py` |
| One shared client cache of that answer | `static/js/background-jobs-data.js` |
| The row element (`<background-job-row>`) | `static/js/background-job-row.js` + `css/background-job-row.css` |
| The chat line in the thread | `static/js/background-job-thread.js` |
| The docked strip above the composer | `static/js/background-strip.js` + `css/background-strip.css` |
| Floor figure and project tile lines | `static/js/background-job-lines.js` |
| Shared with the test-flow row: expand memory, duration, element helper | `static/js/thin-row.js` |

## Rules

- **Never twice.** A job with a test run (joined by `job_id`) is listed under
  `covered`, not `jobs`, and shows as the flow row. A covered job whose flow the
  page cannot draw yet (between two parts of a suite) is drawn as a job row.
  A project tile has no flow row, so there the job line is the only one.
- **The strip decides what the thread hides.** A thread row is hidden only
  while the strip shows the same work. When the work ends it leaves the strip
  and the thread row shows again with its outcome.
- **Thin by default.** Open or closed is kept in `sessionStorage` per place.
- **Phone (960px and below).** Several running things fold into one line with a
  count. The strip has a bounded height and scrolls inside itself.
- **Working, not thinking.** An idle session with a running job reads
  `working` on the Floor, the tile and Working now, with the words "Running a
  background job". A running turn outranks the job.
- **Outcomes.** Finished (exit code 0), Failed (exit code N), and Timed out are
  separate. Floor and tile keep a finished job for 10 minutes.
- **Restart.** Jobs are held in server memory only. After a restart none is
  running; an old chat line reads that there is no record since the restart.
- **Privacy.** Incognito, unattended-sandbox and housekeeping owners are left
  out, as for test runs.
- **Shortened command.** Drops a leading `cd`, environment assignments and the
  test launcher's arguments, cuts paths to the last name, 60 characters, never
  empty. The full command is in the expanded row, as the job was started.

## Checks

`tests/test_job_view.py`, `tools/smoke/background-job-rows.mjs` (1440 and 390).
