# Run ledger: every AI call leaves a record

Backlog dac7c0e5. Goal: apart from the content of incognito chats, nothing Clayrune starts runs untracked.

## Where the records are

`data/usage_breakdown.sqlite`, schema v9. Two tables came with v8 (`mc/run_ledger_store.py`):

- `engine_run`: one row per call or chat turn. Vendor, model, start, end, status, exit code, tokens (NULL = unknown,
  never 0), project, feature and what caused it. The row is written BEFORE the call starts, so a crash leaves a row
  with no end.
- `meter_reading`: vendor meter readings used by the unexplained-use rule.

`session_fact` stays what it was: one row per chat, used for calibration.

v9 adds `vendor_usage_day` and `vendor_usage_read` (`mc/vendor_usage_store.py`): see "OpenAI's daily totals".

Older code cannot open a newer database. After a rollback to a version before the schema step, the usage breakdown
shows an error until the newer version runs again. Nothing else reads this file.

## Modules

| File | Job |
|---|---|
| `mc/run_ledger.py` | `record()`, `because()`, `traced()`; the spool for processes other than the server |
| `mc/run_ledger_chat.py` | one row per chat turn, hooked on `spawn_engine_proc` |
| `mc/run_ledger_spawn_watch.py` | backstop: notices a vendor CLI started by code that recorded nothing |
| `mc/run_ledger_features.py` | names the feature from the calling module |
| `mc/claude_text_result.py` | reads answer and usage from `claude -p --output-format json` (every Claude `oneshot`) |
| `mc/run_ledger_unexplained.py` | compares meter rises with recorded activity |
| `mc/run_ledger_report.py`, `mc/blueprints/run_ledger_routes.py` | `GET /api/system/usage/background?days=7` |
| `static/js/usage-background.js` | the section in the Usage report |
| `mc/vendor_usage_days.py`, `mc/vendor_usage_store.py` | OpenAI's daily Codex totals beside ours |
| `static/js/usage-vendor-days.js` | that table |

## Adding an AI call

Wrap it, then list it as `recorded` in `tests/run_ledger_call_sites.txt`:

```python
with run_ledger.record(feature='login check', provider='claude', kind='check') as run:
    r = subprocess.run(...)
    run.done(exit_code=r.returncode)
```

`tests/test_run_ledger_bypass.py` reads the source of `mc/`, `steward/`, `beacon/`, `server.py` and `app.py` and fails
on any program start, network connection or vendor host that is not in the list. `tools/` is not scanned.

## Incognito

An incognito run is a row named "incognito run" with vendor, times, tokens and exit status: no project, chat id, cause,
model, title or text. A chat row
starts that way and gets its identity only once the live session says it is not incognito. The report shows incognito
rows to a person at the dashboard, not to agents.

## Unexplained use

The label is always "Not started by Clayrune, or not recorded". It is not a cause. A finding is a rise of 3 points or
more beyond what the recorded minutes could have used at the fastest pace ever recorded for that vendor. The meter is
one number for the whole account, so another computer, the phone or a vendor cloud task moves it too.

## OpenAI's daily totals

`codex app-server` answers `account/usage/read` with one token total per UTC day for the whole account. No model call.
Clayrune reads it after an allowance poll, at most once an hour (failures count), and keeps the newest value per day.

Clayrune's side of a day is the sum of two sources that cannot overlap:

- **Chats:** `session_checkpoint` and `session_fact`. A chat's counter is a running total, so a day gets the rise from
  one saved counter to the next. A counter that falls (a new Codex thread) counts from zero.
- **Other calls:** `engine_run` rows with `uses_model`, except chat rows whose session is in the history above.

Tokens are everything read (cached included) plus everything written. A difference is flagged only above 10% **and** 5M:
on days with only Clayrune use the totals were 1.6% to 6% apart. The label is "Not started by Clayrune, or not
recorded", never a cause. A day OpenAI gave no total for shows "no figure". Today's total is still growing.

Not counted: a call with no token figure (the row says how many), and incognito runs when the caller may not see them.

## Known gaps

- A second Clayrune with its own `MC_DATA_DIR` keeps its own ledger. Nothing copies it here.
- Hand-run tools in `tools/` that start a vendor CLI without importing `mc`.
- A vendor CLI a person starts in their own terminal, outside Clayrune.
- Voice chat: the browser talks to Google directly, so the start is recorded and the tokens are unknown.
- The launcher's `claude --version` and CLI install (`app.py`), before the server is up. No model is used.
