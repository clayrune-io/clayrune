"""Follow, stop, settle and recover key-billed Codex runs.

docs/CODEX_KEY_BILLING_SPEC.md sections 5 and 6. The count comes from the
thread's own rollout file, which holds one `token_usage_record` per answer from
OpenAI, the summary request of a compaction included. Older Codex versions write
only `token_count`: there `last_token_usage` is one request, a compaction shows
no usage at all and is booked at the price of one full-window request. Both kinds cover
the whole thread INCLUDING turns the subscription paid for, so only what comes
after the run's baseline is billed.

One `KeyRun` per process owns its ledger row from start to settlement. Its
thread reads the rollout about once a second, reports live spend, and stops the
process tree (this run's own pid, nothing else) when one more request might not
fit under the cap or when the spend can no longer be read. A stopped run keeps
its row, its live spend and its reserve until the process is known to be gone.

A finished request is the only thing the rollout can show. A run that did not
end cleanly may have had one more in flight, which OpenAI can still charge, so
such a run is booked with the price of one more request on top of its count.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Set

from mc import codex_key_budget as budget
from mc import codex_key_prices as prices
from mc.core import _log

POLL_S = 1.0
# Model output has been seen but the rollout shows no usage: how long that may last.
USAGE_GRACE_S = 60.0
# After the process exits the CLI's last rollout write may still be landing.
FINAL_READ_S = 3.0
# Kills tried, one per metering step, before a person is told. They go on after it.
KILL_TRIES = 5

_COUNTERS = ('input_tokens', 'cached_input_tokens', 'output_tokens')


class BadUsage(Exception):
    """The rollout holds a usage record that cannot be trusted, or none can be read."""


# ── reading a rollout ────────────────────────────────────────────────────────

def parse_usage(value: Any) -> Dict[str, int]:
    if not isinstance(value, dict):
        raise BadUsage('a usage record has no token counts')
    out = {}
    for k in _COUNTERS:
        n = value.get(k)
        if type(n) is not int or n < 0:
            raise BadUsage('a usage record has a token count that is not valid')
        out[k] = n
    if out['cached_input_tokens'] > out['input_tokens']:
        raise BadUsage('a usage record counts more cached than sent tokens')
    return out


def empty_baseline() -> Dict[str, Any]:
    return {'records': 0, 'ends': 0, 'total': {k: 0 for k in _COUNTERS}, 'responses': 0,
            'compactions': 0}


class Rollout:
    """Incremental reader of one thread's usage records.

    `skip` is the baseline taken before the run: that many usage records (and
    turn ends) belong to earlier turns. Counting records rather than bytes keeps
    the baseline valid when Codex compresses or expands the file in between. Each
    kind of record has its own count, so a thread that an older Codex version
    began and a newer one resumes is still split in the right place."""

    def __init__(self, path: Path, skip: Optional[Mapping[str, Any]] = None,
                 model: str = '') -> None:
        self.path = Path(path)
        self.model = model
        base = dict(skip or empty_baseline())
        self._skip = int(base['records'])
        self._skip_ends = int(base['ends'])
        self._skip_responses = int(base.get('responses') or 0)
        self._skip_compactions = int(base.get('compactions') or 0)
        self.base_total = parse_usage(base['total'])
        self.records = 0
        self.ends = 0
        self.total = dict(self.base_total) if self._skip else {k: 0 for k in _COUNTERS}
        self.response_records = 0
        self.compactions = 0
        self._listed: List[Dict[str, int]] = []         # from token_count
        self._responses: List[Dict[str, int]] = []      # from token_usage_record
        self._models: List[str] = []                    # the model of each of those
        self._seen: Set[str] = set()                    # response ids, earlier turns' too
        self._summaries: List[int] = []                 # context size at each compaction
        self._context = prices.KEY_CONTEXT_WINDOW
        self.completed = False
        self._pos = 0
        self._rest = b''

    def read(self) -> 'Rollout':
        """Take in whatever was appended. Raises BadUsage / OSError."""
        if self.path.name.endswith('.zst'):
            from mc.agent_runtime import read_codex_rollout_bytes
            data = read_codex_rollout_bytes(self.path)[self._pos:]
        else:
            with open(self.path, 'rb') as fh:
                fh.seek(self._pos)
                data = fh.read()
        self._pos += len(data)
        lines = (self._rest + data).split(b'\n')
        self._rest = lines.pop()          # an unfinished line waits for its end
        for raw in lines:
            if (b'"token_count"' in raw or b'"task_complete"' in raw
                    or b'"token_usage_record"' in raw or b'"compacted"' in raw):
                self._take(raw)
        return self

    def _take(self, raw: bytes) -> None:
        try:
            rec = json.loads(raw)
        except ValueError as e:
            raise BadUsage('a usage record is damaged') from e
        payload = rec.get('payload') if isinstance(rec, dict) else None
        kind = rec.get('type') if isinstance(rec, dict) else None
        if kind == 'token_usage_record':
            return self._take_response(payload)
        if kind == 'compacted':
            self.compactions += 1
            if self.compactions > self._skip_compactions:
                self._summaries.append(self._context)
            return
        if not isinstance(payload, dict) or kind != 'event_msg':
            return          # the words appeared inside a message, not as a record
        if payload.get('type') == 'task_complete':
            self.ends += 1
            if self.ends > self._skip_ends:
                self.completed = not payload.get('error')
            return
        if payload.get('type') != 'token_count' or payload.get('info') is None:
            return          # a quota reading without usage
        info = payload['info']
        if not isinstance(info, dict):
            raise BadUsage('a usage record is damaged')
        total = parse_usage(info.get('total_token_usage'))
        self.records += 1
        if self.records <= self._skip:
            self.total = total
            last = info.get('last_token_usage')
            if isinstance(last, dict) and type(last.get('input_tokens')) is int:
                self._context = last['input_tokens'] or self._context
            return
        if total == self.total:
            return          # Codex repeats the last record when only the quota moved
        if any(total[k] < self.total[k] for k in _COUNTERS):
            raise BadUsage('the token count went backwards')
        self._listed.append(parse_usage(info.get('last_token_usage')))
        self._context = self._listed[-1]['input_tokens'] or self._context
        self.total = total

    def _take_response(self, payload: Any) -> None:
        """One answer from OpenAI. The id makes it count once however often it
        is written."""
        rid = payload.get('response_id') if isinstance(payload, dict) else None
        if not isinstance(rid, str) or not rid:
            raise BadUsage('a usage record names no response')
        usage = parse_usage(payload.get('usage'))
        self.response_records += 1
        if rid in self._seen:
            return
        self._seen.add(rid)
        self._context = usage['input_tokens'] or self._context
        if self.response_records > self._skip_responses:
            self._responses.append(usage)
            self._models.append(str(payload.get('model') or ''))

    @property
    def requests(self) -> List[Dict[str, int]]:
        """The run's requests: per response where Codex wrote those."""
        return self._responses or self._listed

    def baseline(self) -> Dict[str, Any]:
        """Where the thread stands now, for a run that is about to start."""
        return {'records': self.records, 'ends': self.ends, 'total': dict(self.total),
                'responses': self.response_records, 'compactions': self.compactions}

    def usd(self, row: Mapping[str, float]) -> float:
        """Priced per request, and as the change in the thread total; the higher
        one is used, so a request the list missed still counts."""
        def price(r: Mapping[str, int], at: Mapping[str, float]) -> float:
            return prices.request_usd(at, input_tokens=r['input_tokens'],
                                      cached_tokens=r['cached_input_tokens'],
                                      output_tokens=r['output_tokens'])
        if self._responses:
            listed = 0.0
            for r, model in zip(self._responses, self._models):
                cost = price(r, row)
                if self.model and model != self.model:
                    # Not the model this run was priced for: never less than either.
                    cost = max([cost] + [price(r, x) for x in (
                        [prices.PRICES[model]] if model in prices.PRICES
                        else prices.PRICES.values())])
                listed += cost
        else:
            listed = sum(price(r, row) for r in self._listed)
        d = {k: self.total[k] - self.base_total[k] for k in _COUNTERS}
        moved = prices.request_usd(
            row, input_tokens=d['input_tokens'],
            cached_tokens=min(d['cached_input_tokens'], d['input_tokens']),
            output_tokens=d['output_tokens'], long_context=False)
        # A compaction sends the whole context, which has grown since the last count.
        unseen = 0.0 if self._responses else sum(
            prices.next_request_usd(row, max(context, prices.KEY_CONTEXT_WINDOW))
            for context in self._summaries)
        return max(listed, moved) + unseen

    def delta(self) -> Dict[str, int]:
        """The run's tokens, as far as Codex reported them."""
        moved = {k: self.total[k] - self.base_total[k] for k in _COUNTERS}
        return {k: max(moved[k], sum(r[k] for r in self._responses)) for k in _COUNTERS}

    def last_input(self) -> Optional[int]:
        return self.requests[-1]['input_tokens'] if self.requests else None


def find_rollout(thread_id: str) -> Optional[Path]:
    if not thread_id:
        return None
    from mc.agent_runtime import _codex_glob_rollouts
    found = _codex_glob_rollouts(f'rollout-*-{thread_id}')
    if not found:
        return None
    return max(found, key=lambda p: p.stat().st_mtime)


def baseline_for(thread_id: str) -> Dict[str, Any]:
    """The thread's position before a resumed turn. Raises BadUsage / OSError
    when it cannot be read: a run with no known start point is refused."""
    if not thread_id:
        return empty_baseline()
    path = find_rollout(thread_id)
    if path is None:
        raise BadUsage('the conversation file of this Codex thread was not found')
    return Rollout(path).read().baseline()


# ── processes ────────────────────────────────────────────────────────────────

def create_time(pid: Any) -> Optional[float]:
    try:
        import psutil
        return float(psutil.Process(int(pid)).create_time())
    except Exception:
        return None


def is_same_process(pid: Any, started: Any) -> bool:
    """Alive AND the process that was recorded, not a reused pid."""
    if pid is None or started is None:
        return False
    current = create_time(pid)
    return current is not None and abs(current - float(started)) < 1.0


def is_gone(pid: Any, started: Any) -> bool:
    """The recorded process is known to have ended. A process that is there but
    cannot be looked at is NOT known to have ended."""
    if is_same_process(pid, started):
        return False
    if create_time(pid) is not None:
        return True                     # the pid belongs to another process now
    try:
        import psutil
        return not psutil.pid_exists(int(pid))
    except Exception:
        return False


def _kill(pid: int) -> None:
    from mc.agent_runtime import _kill_pid
    _kill_pid(pid)


# ── one run ──────────────────────────────────────────────────────────────────

class KeyRun:
    """A key-billed Codex process, from its ledger row to its settlement."""

    def __init__(self, *, run_id: str, session_id: str, model: str, row: Mapping[str, float],
                 reserve_usd: float, baseline: Mapping[str, Any], thread_id: str = '',
                 secret_name: str = '', secret_version: str = '',
                 cut: Optional[Callable[[], None]] = None) -> None:
        self.run_id = run_id
        self.session_id = session_id
        self.model = model
        self.row = dict(row)
        self.reserve_usd = float(reserve_usd)
        self.baseline = dict(baseline)
        self.thread_id = thread_id
        self.secret_name = secret_name
        self.secret_version = secret_version
        self.pid: Optional[int] = None
        self.created: Optional[float] = None
        self.stopped = ''               # why the meter stopped it, or ''
        self.cut = cut                  # takes the key away from the process
        self.trouble = ''               # an error Codex may still recover from
        self.failure = ''               # the error the run ended on
        self.nothing_in_flight = False  # the failure proves no request is outstanding
        self.cost_usd: Optional[float] = None
        self.settled = threading.Event()
        self._output_at: Optional[float] = None
        self._rollout: Optional[Rollout] = None
        self._counted = 0               # requests seen at the last metering step
        self._kills = 0
        self._ours = False              # we hold the process, so its pid cannot be reused
        self._alive: Callable[[], bool] = lambda: not is_gone(self.pid, self.created)
        self._on_settled: List[Callable[['KeyRun'], None]] = []

    # facts from the reader of the process's output

    def note_thread(self, thread_id: str) -> None:
        if not thread_id or thread_id == self.thread_id:
            return
        if self.thread_id and any(self.baseline['total'].values()):
            _log(f'[codex-key] run {self.run_id[:8]}: resumed thread changed its id', flush=True)
        self.thread_id = thread_id
        self.baseline = empty_baseline()
        self._rollout = None
        try:
            budget.attach(self.run_id, thread_id=thread_id, baseline=self.baseline)
        except (budget.Unreadable, OSError):
            self.stop('unreadable')

    def note_output(self) -> None:
        self.trouble = ''
        if self._output_at is None:
            self._output_at = time.monotonic()

    def note_failure(self, kind: str, *, nothing_in_flight: bool) -> None:
        """The run ended on this. A run that was stopped was cut off mid-request
        whatever Codex says about it afterwards."""
        if not self.failure:
            self.failure = kind
            self.nothing_in_flight = nothing_in_flight and not self.stopped

    # lifecycle

    def start(self, pid: int, alive: Optional[Callable[[], bool]] = None) -> None:
        """Bind the started process and begin metering."""
        self.bind(pid, alive)
        self.follow()

    def follow(self) -> None:
        threading.Thread(target=self._follow, daemon=True,
                         name=f'codex-key-meter-{self.run_id[:8]}').start()

    def bind(self, pid: int, alive: Optional[Callable[[], bool]] = None) -> None:
        """Write the started process down. One whose row cannot be written is
        stopped at once."""
        self.pid, self.created = int(pid), create_time(pid)
        if alive is not None:
            self._alive, self._ours = alive, True
        try:
            known = budget.attach(self.run_id, pid=self.pid, create_time=self.created)
        except (budget.Unreadable, OSError):
            known = False
        if not known:
            self.stop('unreadable')

    def stop(self, why: str) -> None:
        """Take the key away and end the process. If the kill does not work,
        every later metering step tries again."""
        if self.stopped:
            return
        self.stopped = why
        _log(f'[codex-key] stopping run {self.run_id[:8]} ({why})', flush=True)
        self.cut_off()
        self.end_process()

    def cut_off(self) -> None:
        if self.cut is not None:
            try:
                self.cut()
            except Exception as e:
                _log(f'[codex-key] closing the relay failed: {type(e).__name__}', flush=True)

    def end_process(self) -> None:
        """One attempt to end the process, if it is still there and still ours."""
        if self.pid is None or not self._alive():
            return
        if self.created is None and self._ours:
            self.created = create_time(self.pid)
        self._kills += 1
        if self._kills == KILL_TRIES + 1:
            _log(f'[codex-key] run {self.run_id[:8]} does not end (pid {self.pid})', flush=True)
            budget.notify('Codex: a run on the OpenAI API key does not stop', (
                f'Clayrune tried {KILL_TRIES} times to end process {self.pid} and keeps trying. '
                'It can no longer use the key through Clayrune. Its spend still counts against '
                'the cap. End it by hand if it stays.'))
        if not is_same_process(self.pid, self.created):
            return                      # cannot be told apart from someone else's
        try:
            _kill(self.pid)
        except Exception as e:
            _log(f'[codex-key] stop failed for run {self.run_id[:8]}: {type(e).__name__}',
                 flush=True)

    def end_then(self, fn: Callable[[], None]) -> None:
        """Keep trying to end the process, then call `fn`. For a one-shot, which
        has no metering step of its own."""
        def work() -> None:
            while self._alive():
                self.end_process()
                time.sleep(POLL_S)
            fn()
        threading.Thread(target=work, daemon=True,
                         name=f'codex-key-end-{self.run_id[:8]}').start()

    def running(self) -> bool:
        """True until the process is known to have ended."""
        return self.pid is None or self._alive()

    def when_settled(self, fn: Callable[['KeyRun'], None]) -> None:
        if self.settled.is_set():
            fn(self)
        else:
            self._on_settled.append(fn)

    def _read(self) -> Optional[Rollout]:
        if self._rollout is None:
            path = find_rollout(self.thread_id)
            if path is None:
                return None
            self._rollout = Rollout(path, self.baseline, self.model)
        return self._rollout.read()

    def check(self) -> None:
        """One metering step. Stops the run on anything it cannot vouch for, and
        goes on counting a stopped one that has not ended yet."""
        if self.stopped:
            self.end_process()
        try:
            roll = self._read()
            if roll is None or not roll.requests:
                if (self._output_at is not None
                        and time.monotonic() - self._output_at > USAGE_GRACE_S):
                    self.stop('unmetered')
                return
            if len(roll.requests) > self._counted:
                self._counted, self.trouble = len(roll.requests), ''    # OpenAI answers again
            left = budget.report_live(self.run_id, roll.usd(self.row))
            if left is None:
                self.stop('unreadable')
            elif left < prices.next_request_usd(self.row, roll.last_input() or 0):
                if not roll.completed:
                    self.stop('cap')
        except BadUsage:
            self.stop('unmetered')
        except (budget.Unreadable, OSError) as e:
            if not self.stopped:
                _log(f'[codex-key] meter read failed: {type(e).__name__}', flush=True)
            self.stop('unreadable')

    def _follow(self) -> None:
        while self._alive():
            try:
                self.check()
            except Exception as e:
                if not self.stopped:
                    _log(f'[codex-key] meter failed: {type(e).__name__}: {e}', flush=True)
                self.stop('unmetered')
            time.sleep(POLL_S)
        self.finish()

    def finish(self) -> None:
        """Settle once the process is gone. Safe to call twice."""
        self.cut_off()
        usd, how, tokens = final_cost(self)
        for attempt in range(3):
            try:
                booked = budget.settle(self.run_id, usd, how=how, tokens=tokens)
                if booked is not None:
                    self.cost_usd = booked
                break
            except (budget.Unreadable, OSError) as e:
                # The row stays, its reserve stays held, and the gate refuses on
                # a file it cannot read. The next start settles it.
                _log(f'[codex-key] settlement failed: {type(e).__name__}', flush=True)
                time.sleep(0.2 * (attempt + 1))
        if self.stopped == 'cap':
            _cap_notice()
        self.settled.set()
        for fn in self._on_settled:
            try:
                fn(self)
            except Exception as e:
                _log(f'[codex-key] settled hook failed: {type(e).__name__}', flush=True)


def final_cost(run: KeyRun) -> 'tuple[float, str, Dict[str, int]]':
    """What a finished run is booked at, how that was reached, and its tokens."""
    deadline = time.monotonic() + FINAL_READ_S
    while True:
        try:
            roll = run._read()
        except (BadUsage, OSError):
            return run.reserve_usd, 'reserve: usage could not be read', {}
        if (roll is not None and roll.completed) or run.nothing_in_flight:
            break
        if run.stopped or time.monotonic() >= deadline:
            break
        time.sleep(0.1)
    if roll is None:
        if run.nothing_in_flight:
            return 0.0, 'no request was accepted', {}
        return run.reserve_usd, 'reserve: no usage was reported', {}
    usd, tokens = roll.usd(run.row), roll.delta()
    if run.nothing_in_flight or (roll.completed and roll.requests):
        return usd, 'counted', tokens
    last = roll.last_input()
    if last is None:
        return max(usd, run.reserve_usd), 'reserve: no usage was reported', tokens
    return (usd + prices.next_request_usd(run.row, last),
            'counted, plus one request that was cut off', tokens)


def _cap_notice() -> None:
    try:
        win = budget.status()['window'] or {}
        cap = float(budget.load_settings()['cap_usd'])
        budget.notify_cap(
            f"A Codex run was stopped: ${float(win.get('spent_usd') or 0):.2f} of "
            f"${cap:.2f} spent. The Codex weekly quota resets "
            f"{budget.show_time(win.get('resets_at'))}.")
    except (budget.Unreadable, OSError) as e:
        _log(f'[codex-key] cap notice skipped: {type(e).__name__}', flush=True)


# ── after a restart ──────────────────────────────────────────────────────────

def recover() -> List[KeyRun]:
    """Settle every row whose process is gone and go on metering every row whose
    process still runs. Called once at server start, before any Codex start."""
    try:
        rows = budget.running()
    except budget.Unreadable as e:
        _log(f'[codex-key] recovery skipped: {e}', flush=True)
        return []
    out = []
    for run_id, r in rows.items():
        row = prices.clean_row(r.get('rates'))
        if row is None:
            _settle_at_reserve(run_id, r)
            continue
        run = KeyRun(run_id=run_id, session_id=r['session_id'], model=r['model'], row=row,
                     reserve_usd=r['reserve_usd'], baseline=r['baseline'],
                     thread_id=r.get('thread_id') or '', secret_name=r.get('secret_name') or '',
                     secret_version=r.get('secret_version') or '')
        run.pid, run.created = r['pid'], r.get('create_time')
        if r['pid'] is None or r.get('create_time') is None:
            # The server died between the reservation and noting the process, so
            # whether one started is unknown.
            _settle_at_reserve(run_id, r)
            run.settled.set()
        elif not is_gone(run.pid, run.created):
            run.note_output()          # the 60 s clock starts now, not never
            run.follow()
        else:
            run.finish()
        out.append(run)
    return out


def _settle_at_reserve(run_id: str, row: Mapping[str, Any]) -> None:
    try:
        budget.settle(run_id, float(row['reserve_usd']), how='reserve: the start was not recorded')
    except (budget.Unreadable, OSError) as e:
        _log(f'[codex-key] settlement failed: {type(e).__name__}', flush=True)


# ── one-shots ────────────────────────────────────────────────────────────────

def oneshot_cost(stdout: str, row: Mapping[str, float], reserve_usd: float
                 ) -> 'tuple[float, str, Dict[str, int]]':
    """A one-shot has no rollout: price its `turn.completed` usage, or book the
    whole reserve when it reported none. Its usage may cover several requests,
    so it is priced as one: never less than the parts."""
    for line in reversed((stdout or '').splitlines()):
        if '"turn.completed"' not in line:
            continue
        try:
            msg = json.loads(line)
            usage = parse_usage(msg.get('usage')) if msg.get('type') == 'turn.completed' else None
        except (ValueError, AttributeError, BadUsage):
            break
        if usage is not None:
            return (prices.request_usd(
                row, input_tokens=usage['input_tokens'],
                cached_tokens=usage['cached_input_tokens'],
                output_tokens=usage['output_tokens']), 'counted', usage)
    return reserve_usd, 'reserve: no usage was reported', {}
