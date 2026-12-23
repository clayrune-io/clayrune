# Run ledger: every AI call leaves a record

Backlog dac7c0e5. Goal: apart from the content of incognito chats, nothing Clayrune starts runs untracked.

## Where the records are

`data/usage_breakdown.sqlite`, schema v8, two added tables (`mc/run_ledger_store.py`):

- `engine_run`: one row per call or chat turn. Vendor, model, start, end, status, exit code, tokens (NULL = unknown,
  never 0), project, feature and what caused it. The row is written BEFORE the call starts, so a crash leaves a row
  with no end.
- `meter_reading`: vendor meter readings used by the unexplained-use rule.

`session_fact` stays what it was: one row per chat, used for calibration.

The older code cannot open a v8 database. After a rollback to a version before this change, the usage breakdown shows
an error until the newer version runs again. Nothing else reads this file.

## Modules

| File | Job |
|---|---|
| `mc/run_ledger.py` | `record()`, `because()`, `traced()`; the spool for processes other than the server |
| `mc/run_ledger_chat.py` | one row per chat turn, hooked on `spawn_engine_proc` |
| `mc/run_ledger_spawn_watch.py` | backstop: notices a vendor CLI started by code that recorded nothing |
| `mc/run_ledger_features.py` | names the feature from the calling module |
| `mc/run_ledger_unexplained.py` | compares meter rises with recorded activity |
| `mc/run_ledger_report.py`, `mc/blueprints/run_ledger_routes.py` | `GET /api/system/usage/background?days=7` |
| `static/js/usage-background.js` | the section in the Usage report |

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

## Known gaps

- A second Clayrune with its own `MC_DATA_DIR` keeps its own ledger. Nothing copies it here.
- Hand-run tools in `tools/` that start a vendor CLI without importing `mc`.
- A vendor CLI a person starts in their own terminal, outside Clayrune.
- Voice chat: the browser talks to Google directly, so the start is recorded and the tokens are unknown.
- The launcher's `claude --version` and CLI install (`app.py`), before the server is up. No model is used.
