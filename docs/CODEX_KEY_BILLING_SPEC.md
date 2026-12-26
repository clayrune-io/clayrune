# Codex on the OpenAI API key when the weekly quota is out: build spec

Asked for by Ron, 2026-12-25. When the Codex subscription's weekly quota is
used up, Codex runs continue on an OpenAI Platform API key from the vault, under
a dollar cap per quota window (default $25), then return to the subscription
after the reset. Off on a fresh install; a person turns it on with the dashboard
passcode.

Prior art to read first: `docs/API_CREDITS_SESSION.md`, `mc/api_credits_*.py`,
and SF31, the SF ledger-overwrite finding and SFL83-SFL88 in
`docs/_review/2026-11-16_11_surfaces.md` section 5.14. Those are real defects of
the Claude version. Do not repeat them here.

## 1. Which account a run bills

Decided before EVERY Codex process start (each Codex turn is its own process, so
this is per turn, attended and unattended alike). There is no sticky choice.

1. Weekly quota not proven out: subscription, exactly as today.
2. Proven out, feature on, everything in section 3 passes: the key.
3. Proven out, otherwise: refuse, naming the cause. The existing opt-in
   `engine_fallback_order` and tier fallback still act on that refusal as today.

"Proven out" is one of:
- a live snapshot (`CodexRuntime.read_rate_limits`) whose WEEKLY window (by its
  duration, not by its position as primary/secondary) is at 100% or is named as
  the limit reached;
- a standing `allowance_state` record for codex when the live snapshot does not
  answer, and only if its `resets_at` is more than 5 hours after `recorded_at`
  (a 5-hour window cannot reset later than that).

NOT proof: 98 or 99%, an unknown percentage, a failed probe on its own, an
`unverified` record, or a 5-hour limit. A 5-hour limit keeps today's refusal.
A live snapshot that says usage is allowed wins over a record.

Do not add a blocking probe to every ordinary subscription start. Use the record,
and a stored live reading no older than 5 minutes.

`_mode_a_reader._finish_turn` calls `clear_exhaustion('codex')` after any
successful turn. A key-billed success says nothing about the subscription, so it
must NOT clear the record. In the same way, an error from a key-billed run must
never be recorded as subscription exhaustion.

## 2. The window

The cap covers one weekly quota window, identified by the vendor's weekly
`resets_at`. The vendor's value drifts by seconds, and a vendor can reset early.
So the ledger opens a new window only once the stored `resets_at` has passed. An
earlier or later value seen before then never opens an empty window. Moving a
window, or any other route to a fresh allowance, must not be reachable from
settings without the passcode (that was SF31).

## 3. The gate (all must hold, else refuse; none may fall through to spending)

- feature on, not halted
- ledger, settings and pending-run records all parse strictly
- model is explicit and priced. Codex's own unnamed default is not priced
- vault unlocked, secret present, value non-empty
- `cap - spent - live spend of running runs - reserves of running runs >= reserve`

The check and the reservation are ONE step under one lock, with a cross-process
lock if more than one process can write. Ten starts at once must not all pass.

`reserve` = the price of one request at the key-run context window (272,000, see
section 4) with nothing cached, at the cache-write rate, plus 16,000 output
tokens. Computed from the price table, not configured. For scale, in dollars:
gpt-6.3-astra 3.36, gpt-6.2-sol 0.84, gpt-6-luna 0.04.

At most 2 key runs at once (a setting; raising it needs the passcode), because
each running one can overshoot by one request.

Each refusal has its own message: cap reached (spend, cap, reset time), vault
locked, key missing, key rejected, balance empty, model not priced, records
unreadable, feature off.

## 4. The child process

The key stays inside the server (`mc/codex_key_relay.py`, review round 1). Codex
gives its whole environment to the user's hooks and to the `notify` program, so a
key-billed child gets a token for this one run as `CODEX_API_KEY`, in its own env
dict, and `openai_base_url` pinned to a loopback relay that puts the real key on
the request. The key is never in any environment, `provider_env.json`, a spec
file, argv, the session record or a log. The shim launch path persists env NAMES
only: verify that still holds.

A key-billed child is also started so that nothing can spend outside its count:

- the standard price tier is pinned explicitly, whatever `~/.codex/config.toml`
  says (a config with `service_tier = "priority"` doubles the price). See
  section 8.
- `model_context_window=272000` is pinned (never above the model's own window).
  Above 272,000 input tokens OpenAI doubles input and raises output 1.5 times for
  the whole request, and Codex's default for some models is 500,000. A request
  that does go over is priced at the long rate. Confirm in a rollout that the pin
  takes effect.
- `CODEX_API_KEY` excluded from the shell tool's environment and not passed to
  MCP servers. An agent that runs `codex exec` from its own shell must land on
  the subscription login, not on the key. Prove this with a test of the real argv
  and, where it needs no paid call, against the real CLI.
- sub-agents off, image generation off, hosted web search off if it is charged
  per call. These run as separate threads or fees the parent's count omits.
- `retry_without_model` must not run on a key-billed turn.

A subscription child gets none of this and its argv and env stay byte-identical
to today's. If `CODEX_API_KEY` is already in the server's environment (API-only
installs), leave that install alone and say in the status that this feature does
not apply.

One-shots (`CodexRuntime.oneshot`) go through the same gate. They are
`--ephemeral`, so they have no rollout: book `turn.completed` usage, and book the
whole reserve when a one-shot ends without reporting usage.

## 5. Counting

Source: the thread's rollout `token_count` records (`last_token_usage` is one
request, `total_token_usage` is cumulative over the thread INCLUDING earlier
subscription turns). See `mc/codex_usage_checkpoint.py` for its known traps.

- Record the thread's position before the spawn; only later records are billed.
- Price per REQUEST, because long-context pricing depends on one request's size.
  Cross-check the sum against the change in the cumulative total and book the
  higher of the two.
- `token_count` leaves out the requests that compact a conversation. A rollout
  also has one `token_usage_record` per answer, compaction included: count those,
  once per `response_id`, and book the higher of the two counts. A rollout without
  them books the price of one more request for each compaction.
- `input_tokens` includes the cached part. Price the cached part at the cached
  rate and ALL the rest at the 30-minute cache-write rate (1.25 times input).
  OpenAI bills written tokens at that rate, and Codex rollouts reported
  `cache_write_input_tokens: 0` on every one of 481 recent subscription requests,
  so that field cannot be trusted to show them.
- Write a pending-run row before the spawn: run id, session id, pid and start
  time, model, reserve, window, baseline. Settle it once, idempotently.
- After a server crash or restart, a row whose process is gone is settled from
  its rollout. If that cannot be read, book the whole reserve. A row whose
  process is still alive is adopted and keeps being metered.
- A damaged ledger is never overwritten by any writer.
- Only the first time the feature is turned on creates a ledger. One that is
  missing or damaged later refuses every run, whatever is saved in settings, until
  a person restarts the count with the passcode
  (`POST /api/codex-key/restart-count`). The damaged file is kept.

## 6. Stopping a run at the cap

A meter per key-billed run follows the rollout while it runs and updates live
spend. It stops the process tree when

    cap - spent - live spend of all key runs < price of one more request
    (last request's input, uncached, plus 16,000 output)

It also stops the run if it cannot read usage: no usage record within 60 s of the
first model output, or a record it cannot parse. Unmetered is not allowed to
continue.

Kill only the pid this run started, through the existing process-tree helper, and
check pid and start time again before every try. Stopping first closes the run's
relay lane, which cuts the request under way and refuses the next. The kill is
then tried again at every metering step until the process is confirmed gone; after
5 tries a person is told once. Until then the run keeps its row, and its spend
and reserve keep counting against the cap.

Remaining overshoot: requests already in flight, one per running key run. Look for
a per-request output limit in Codex; if there is none, the worst case uses the
model's maximum output (128,000 unless OpenAI states another figure), not the
16,000 in the reserve. State it in dollars per model in the doc and in Settings,
computed from the price table.

## 7. When a limit lands in the middle of a turn

- Subscription runs out mid-turn, and the turn has produced NO output and NO tool
  call: run the same turn once on the key. Nothing happened yet, so nothing can
  repeat. Once per turn, never a loop.
- Subscription runs out after any output or tool call: do NOT replay. The chat
  says the weekly quota ran out part-way, the work so far is kept, and the next
  message continues the same conversation on the key. An unattended run reports
  this to whoever started it as an incomplete run, not as a success. Check how
  `mc/limit_resume.py` parks such runs today and do not let both act on one run.
- A key-billed run stopped at the cap: same, no replay, and the message says the
  cap was reached.
- Key rejected (401) or balance empty, and the run ENDS on it: halt the feature,
  one notice, no retry. Codex prints "Reconnecting... 1/5" for errors it goes on to
  recover from; those halt nothing, and later output or usage clears them.
  The halt clears when a person saves the settings with the passcode or presses
  Try again, or when the vault entry's `updated_at` changes.
- `balance_empty` includes HTTP 429 with code `credit_balance_exhausted` (no
  credits left). An ordinary 429 rate limit halts nothing.
- `org_not_allowed`: the code starts with `codex_byok_restricted`, or the message
  says the organization cannot be used for Codex. OpenAI answers HTTP 400 while
  the organization is enrolled in the monthly API credits benefit. It is checked
  before the other kinds and halts the same way. Nothing was accepted, so a run
  whose first request got it is booked at $0; requests already counted stay
  booked. The organization owner cancels the benefit, or another organization's
  key is used. Any other 400 is handled as before.

Resuming a subscription-made thread on the key may be refused, because stored
encrypted reasoning can belong to the other account. If the API returns that
error before any output, start a fresh thread once with the existing
`_compose_respawn_prompt` path and say so in the chat. Any other error: stop.

## 8. Decisions taken for the build

- ChatGPT credits bought after the subscription refused: the balance in the first
  reading after the refusal is kept with the record. Only a HIGHER balance later
  clears the record, and the subscription is tried again.
- Standard tier on every key run, never priority: priority costs exactly twice as
  much for these models. No Fast option in this build; Settings says so. This
  replaces "tier" and "choose Fast" wherever section 9 lists them.
- Order is subscription, key, then any configured fallback to another vendor.
- Cap notice goes out once per window through the existing notifier.

## 9. What a person sees

- Chat: a key-billed run carries a badge "OpenAI API key" with the run's cost, at
  desktop and phone width (MC-1251: the Claude badge is hidden at 390 px).
  A line in the chat when a run switches account, both ways.
- Usage view: spend against the cap, window reset time, runs on the key.
- Settings > Agent Providers > Codex: on/off, cap, which vault entry (name only),
  tier, spend so far, worst-case overshoot, halt reason with Try again. The card
  says ChatGPT-hosted connectors and sub-agents are unavailable on key runs.
- Passcode needed: turn on, raise the cap, change the vault entry, choose Fast,
  change prices, clear a halt. Lowering the cap or turning off needs none. An
  unattended agent may read the status and change nothing.
- Every dollar figure is labelled as Clayrune's own count, not OpenAI's bill.

## 10. Files

New modules, one concern each: `mc/codex_key_prices.py` (data, source URL, date),
`mc/codex_key_budget.py` (settings, window, ledger, reservations),
`mc/codex_key_billing.py` (the decision, child env and args),
`mc/codex_key_meter.py` (follow, stop, settle, recover),
`mc/codex_key_relay.py` (holds the key, passes a run's requests to OpenAI),
`mc/blueprints/codex_key_routes.py`, `static/js/codex-key-billing.js`. Edits to
`mc/agent_runtime.py` and `agent_routes.py` are call sites only. Records live in
`data/`, never `data/projects/`, and are gitignored. No operator-specific values
in the repo: the vault entry name is a setting with no default.

## 11. Tests

Fakes only. No test may read the real vault, reach the network, or start the real
Codex with a key. Cover each numbered rule above, and these by name:

- 98%, 99%, unknown, failed probe and 5-hour limit all stay on the subscription
- key success leaves the exhaustion record; window passes, next run is subscription
- 10 simultaneous starts against headroom for one
- ledger filled with NUL bytes: every writer refuses, the gate refuses
- crash after spawn, before settlement; restart while the run is alive
- early vendor reset does not refill the cap
- the key value appears in no log line, session record, error, argv or shim file,
  including when the CLI echoes it back in an error
- mid-turn exhaustion after a tool call is not replayed; before any output, once
- subscription argv and env unchanged when the feature is off, and when it is on

## 12. Prices (read 2026-12-25)

Source: https://developers.openai.com/api/docs/pricing , US dollars per million
tokens, standard tier, up to 272,000 input tokens. Above that: input, cached and
write are 2 times, output 1.5 times.

| Model | Input | Cached | 30m write | Output |
|---|---|---|---|---|
| gpt-6.3-astra | 8.00 | 0.40 | 10.00 | 40.00 |
| gpt-6.2-astra | 8.00 | 0.40 | 10.00 | 40.00 |
| gpt-6-astra | 10.00 | 1.00 | 12.50 | 50.00 |
| gpt-6.2-sol | 2.00 | 0.10 | 2.50 | 10.00 |
| gpt-6.1-sol | 2.00 | 0.10 | 2.50 | 10.00 |
| gpt-6-sol | 2.00 | 0.20 | 2.50 | 10.00 |
| gpt-6.1-terra | 1.00 | 0.05 | 1.25 | 5.00 |
| gpt-6-luna | 0.10 | 0.01 | 0.125 | 0.50 |
| gpt-5.6-sol | 5.00 | 0.50 | 6.25 | 30.00 |
| gpt-5.6-terra | 2.00 | 0.20 | 2.50 | 12.00 |
| gpt-5.6-luna | 0.20 | 0.02 | 0.25 | 1.20 |

Any other model is unpriced and refuses. Data residency adds 10 percent; not
assumed. Web search costs 10 dollars per 1,000 calls plus tokens, so it is off on
key runs.

## 13. Order of work

Unit A: everything except section 9's screens (the chat text lines are in A).
Unit B: the screens, after A is reviewed. Unit A documents the status and
settings JSON in `data/agent_reference/CLAYRUNE_API.md`; unit B builds on that.

## 14. As built (unit A, 2026-12-25)

**Worst-case overshoot past the cap, in dollars.** Codex has no per-request
output limit, so this assumes a full 272,000-token request with nothing cached
and 128,000 tokens of output, plus the input of the request sent before the stop
takes effect. The meter looks once a second. `price_list()` computes these.

| Model | Reserve per run | Overshoot, one run | Overshoot, two runs (default) |
|---|---|---|---|
| gpt-5.6-luna | 0.09 | 0.29 | 0.58 |
| gpt-5.6-sol | 2.18 | 7.24 | 14.48 |
| gpt-5.6-terra | 0.87 | 2.90 | 5.79 |
| gpt-6-astra | 4.20 | 13.20 | 26.40 |
| gpt-6-luna | 0.04 | 0.13 | 0.26 |
| gpt-6-sol | 0.84 | 2.64 | 5.28 |
| gpt-6.1-sol | 0.84 | 2.64 | 5.28 |
| gpt-6.1-terra | 0.42 | 1.32 | 2.64 |
| gpt-6.2-astra | 3.36 | 10.56 | 21.12 |
| gpt-6.2-sol | 0.84 | 2.64 | 5.28 |
| gpt-6.3-astra | 3.36 | 10.56 | 21.12 |

**Pins on a key run**, measured with codex-cli 0.180.0 against a fake local API
and a fake key: `service_tier="default"`, `features.fast_mode=false` (the tier
alone does not undo a resumed thread's saved priority tier),
`model_context_window=272000`, `web_search="disabled"`,
`features.multi_agent=false`,
`features.multi_agent_v2.max_concurrent_threads_per_session=1`,
`features.image_generation=false`, `features.memories=false`, and
`shell_environment_policy.exclude` with `CODEX_API_KEY` added to the user's own
list. Not `agents.enabled=false`: the thread saves it, so sub-agents would stay
off on the subscription afterwards.

**Where Codex starts.** Turns that can bill: `_mode_a_dispatch` (first turn) and
`CodexRuntime._spawn_turn` (follow-up, retry without a model, second start), both
through `codex_key_billing.spawn_turn`; and `CodexRuntime.oneshot`, through
`codex_key_billing.oneshot`. A new Codex start must use one of these. The rest
never get the key and call no model: `--version`, `login status`, `login`, and
the app-server quota and usage reads.

**Also refused**, beyond section 3: a Codex config that points at another server
than OpenAI, one that hands `CODEX_API_KEY` to an MCP server, a config.toml that
cannot be read, and a resumed conversation whose past usage cannot be read.

**Restart survival.** A key run never uses the restart shim, whose output file
would hold the CLI's raw output. It ends with the server and is booked on the
next start.

**After a hard server crash** nobody meters a run, and nobody can spend on it
either: the relay dies with the server. Measured with codex-cli 0.180.0 and a fake
API, killing the server while one long answer was streaming: the request was cut
0.1 s later and Codex had ended by then. With the key in Codex's own hands the
same request ran to its end, 5.9 s after the crash, and Codex ended at its next
line of output. The run's row is settled on the next server start.

**Known limits.**

- A request that a reconnect dropped is not booked. Codex reports no usage for it,
  and it is not proven whether OpenAI bills it.
- The cap and the spend record are files in `data/`. Anyone, or any agent, that can
  write files there can change them. The passcode guards the API, not the disk.
- The token a hook or `notify` program can see works on this computer only, for
  this run only, and only for model requests. A hook that used it on purpose would
  spend on the key without being counted, for as long as that run lasts.
