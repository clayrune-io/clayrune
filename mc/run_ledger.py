"""Run ledger: every vendor call Clayrune makes leaves a row when it STARTS
(dac7c0e5, "nothing runs untracked").

    with run_ledger.record(feature='login check', provider='claude', kind='check') as run:
        r = subprocess.run(...)
        run.done(exit_code=r.returncode)

  record()      one call. An exception marks the row failed and is re-raised.
  because(...)  why calls inside the block run (session, schedule, project).
                A Flask request is used when nobody said. `private=True` makes
                every row inside an incognito row.
  traced(...)   decorator form, used for the engines' own methods.

Rules this module keeps:
  * A row is written BEFORE the call, so a crash leaves "end never seen".
  * No row holds a prompt, title, argument list, URL or answer.
  * A failing ledger never breaks the call it describes: it logs and goes on.
  * Same vendor nested inside a recorded call is the SAME call. Another vendor
    nested inside it (a text call moved to the paid API) is its own row, and an
    outer row that never started its CLI says "not_started", not "ok".

The server process writes to the database. Any other process (a tool script
that imports `mc`) appends to a spool file the server reads in: only one code
version may ever migrate the database. Under pytest the ledger is off until a
test calls `configure`.

Unwrapped vendor CLI starts are caught by mc/run_ledger_spawn_watch.py. Chats
are recorded per turn by mc/run_ledger_chat.py.
"""
from __future__ import annotations

import contextlib
import contextvars
import functools
import inspect
import json
import os
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from mc import run_ledger_store as _rows
from mc.core import _log

SPOOL_DIRNAME = 'run_ledger_spool'

_lock = threading.Lock()
_db_path: Optional[Path] = None      # set: this process owns the database
_spool_dir: Optional[Path] = None    # set: append here instead
_disabled = False

_current: contextvars.ContextVar[Optional['Run']] = contextvars.ContextVar('mc_run', default=None)
_why: contextvars.ContextVar[dict] = contextvars.ContextVar('mc_run_why', default={})


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── where rows go ────────────────────────────────────────────────────────────

def configure(db_path: Any) -> None:
    """The server process: write to the database (tests: a temp one)."""
    global _db_path, _disabled
    _db_path = Path(db_path) if db_path is not None else None
    _disabled = False


def configure_spool(directory: Any) -> None:
    global _spool_dir
    _spool_dir = Path(directory) if directory is not None else None


def data_root() -> Path:
    """`<data root>/data`, resolved like server._resolve_dirs()."""
    env = os.environ.get('MC_DATA_DIR')
    if env:
        return Path(env) / 'data'
    if getattr(sys, 'frozen', False):
        return Path(os.environ.get('APPDATA', str(Path.home()))) / 'MissionControl' / 'data'
    return Path(__file__).resolve().parent.parent / 'data'


def enabled() -> bool:
    if _disabled:
        return False
    return bool(_db_path or _spool_dir or 'pytest' not in sys.modules)


def _write(op: str, *args: Any) -> None:
    """One ledger write. The database when this process owns it; else, or when
    that fails, the spool. Never raises."""
    try:
        if _db_path is not None:
            try:
                apply(_db_path, [(op, args)])
                return
            except Exception as e:
                _log(f'[run-ledger] database write failed, using the spool: {type(e).__name__}: {e}',
                     flush=True)
        folder = _spool_dir or data_root() / SPOOL_DIRNAME
        folder.mkdir(parents=True, exist_ok=True)
        with _lock, open(folder / f'{os.getpid()}.jsonl', 'a', encoding='utf-8') as f:
            f.write(json.dumps([op, args]) + '\n')
    except Exception as e:
        _log(f'[run-ledger] a {op} row was LOST: {type(e).__name__}: {e}', flush=True)


_OPS: dict[str, Callable[..., Any]] = {
    'insert': _rows.insert_run, 'end': _rows.end_run, 'reveal': _rows.reveal_run,
    'check': _rows.count_check,
}


def apply(db_path: Path, ops: list) -> None:
    from mc.usage_breakdown_store import UsageBreakdownStore
    with UsageBreakdownStore(db_path)._connection(write=True) as db:
        for op, args in ops:
            _OPS[op](db, *args)


def ingest_spool(directory: Optional[Path] = None) -> int:
    """Move rows other processes left behind into the database. A file is
    taken by renaming it, so a row is read once; one still being written by a
    live process is simply re-created by its next row."""
    folder = directory or _spool_dir or data_root() / SPOOL_DIRNAME
    if _db_path is None or not folder.is_dir():
        return 0
    count = 0
    for path in sorted(folder.glob('*.jsonl')):
        try:
            path.rename(path.with_suffix(f'.{uuid.uuid4().hex[:8]}.taken'))
        except OSError:
            continue                      # open in its writer right now; next time
    for path in sorted(folder.glob('*.taken')):
        ops = []
        try:
            for line in path.read_text(encoding='utf-8').splitlines():
                try:
                    op, args = json.loads(line)
                    if op in _OPS:
                        ops.append((op, args))
                except (ValueError, TypeError):
                    _log(f'[run-ledger] unreadable spool line in {path.name}', flush=True)
            apply(_db_path, ops)
            path.unlink()
            count += len(ops)
        except Exception as e:
            _log(f'[run-ledger] spool file {path.name} not read in: {e}', flush=True)
    return count


# ── why a call runs ──────────────────────────────────────────────────────────

@contextlib.contextmanager
def because(cause: str = '', *, project_id: Optional[str] = None, feature: str = '',
            housekeeping: Optional[bool] = None, private: bool = False) -> Iterator[None]:
    """Calls inside run because of `cause` ("session:ab12", "schedule:cd34").
    An inner block adds to an outer one; `private` can only be switched on."""
    merged = dict(_why.get())
    for key, value in (('cause', cause), ('project_id', project_id), ('feature', feature),
                       ('housekeeping', housekeeping)):
        if value:
            merged[key] = value
    if private:
        merged['private'] = True
    token = _why.set(merged)
    try:
        yield
    finally:
        _why.reset(token)


def caused_by(describe: Callable[..., dict]) -> Callable:
    """Decorator form of `because`: `describe` gets the call's own arguments
    and returns the `because` fields."""
    def wrap(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def call(*args: Any, **kwargs: Any) -> Any:
            try:
                why = describe(*args, **kwargs)
            except Exception as e:
                _log(f'[run-ledger] cause of {fn.__name__} unreadable: {e}', flush=True)
                why = {}
            with because(**why):
                return fn(*args, **kwargs)
        return call
    return wrap


def carry(fn: Callable) -> Callable:
    """`fn` for another thread, keeping the reason known here."""
    why = {**_request_cause(), **_why.get()}

    @functools.wraps(fn)
    def call(*args: Any, **kwargs: Any) -> Any:
        token = _why.set(why)
        try:
            return fn(*args, **kwargs)
        finally:
            _why.reset(token)
    return call


def _request_cause() -> dict:
    flask = sys.modules.get('flask')
    try:
        if flask is None or not flask.has_request_context():
            return {}
        rule = flask.request.url_rule
        args = flask.request.view_args or {}
        return {'cause': f'request:{rule.rule}' if rule else 'request',
                'project_id': args.get('project_id') or args.get('pid')}
    except Exception as e:
        _log(f'[run-ledger] request cause unreadable: {e}', flush=True)
        return {}


def caller(skip: tuple = ()) -> str:
    """`module.function` of the code outside the ledger and the engine layer
    that asked for this call: names from source, never data."""
    frame = inspect.currentframe()
    fallback = 'unknown'
    try:
        while frame is not None:
            module = str(frame.f_globals.get('__name__') or '')
            name = f'{module}.{frame.f_code.co_name}'
            if not (module.startswith(_NOT_A_CALLER) or module in skip or name in _PASS_THROUGH
                    or frame.f_code.co_name.startswith('<')):
                if module == 'mc' or module.startswith(('mc.', 'mc_', 'server', '__main__', 'tools')):
                    return name
                if fallback == 'unknown':
                    fallback = name
            frame = frame.f_back
        return fallback
    finally:
        del frame


_NOT_A_CALLER = (
    'mc.run_ledger', 'mc.agent_runtime', 'mc.transform_', 'mc.api_credits_', 'mc.launch_transaction',
    'mc.agent_mail_continuation', 'subprocess', 'contextlib', 'functools', 'threading', 'concurrent.')
# Shared helpers every memory call goes through: the feature is who called them.
_PASS_THROUGH = {'mc.allowance_probe.codex_app_server_call',
                 'mc.memory._scribe_call', 'mc.memory._model_call', 'mc.memory._provider_transform',
                 'mc.distiller._model_call'}


# ── the row ──────────────────────────────────────────────────────────────────

class Run:
    """An open row. `done` may be called once with what the call reported;
    `record` closes the row whatever happens."""

    def __init__(self, row: dict):
        self.row = row
        self.provider = row['provider']
        self.spawned = False
        self.closed = False
        self._facts: dict[str, Any] = {}

    @property
    def run_id(self) -> str:
        return self.row['run_id']

    def done(self, *, status: str = '', exit_code: Optional[int] = None, model: str = '',
             usage: Any = None, error_type: str = '', tokens: tuple = (None, None)) -> None:
        """Facts for the end of the row. An exit code decides ok/failed when no
        status is given."""
        if not status and exit_code is not None:
            status = 'ok' if exit_code == 0 else 'failed'
        tokens_in, tokens_out = tokens_of(usage) if usage is not None else tokens
        for key, value in (('status', status), ('exit_code', exit_code), ('model', model),
                           ('error_type', error_type), ('tokens_in', tokens_in),
                           ('tokens_out', tokens_out)):
            if value not in (None, ''):
                self._facts[key] = value

    def close(self, status: str = '', *, at: str = '', **facts: Any) -> None:
        if self.closed:
            return
        self.closed = True
        self.done(status='' if self._facts.get('status') else status, **facts)
        out = {'ended_at': at or now(), 'status': 'ok', **self._facts}
        _write('end', self.run_id, out)


def tokens_of(usage: Any) -> tuple[Optional[int], Optional[int]]:
    """(everything the model read, everything it wrote), None when unknown."""
    if not isinstance(usage, dict):
        return None, None
    reads = [usage.get(k) for k in ('input_tokens', 'cache_read_input_tokens',
                                    'cache_creation_input_tokens')]
    known = [int(v) for v in reads if isinstance(v, (int, float))]
    out = usage.get('output_tokens')
    return (sum(known) if known else None,
            int(out) if isinstance(out, (int, float)) else None)


def start(*, provider: str, kind: str = 'text', feature: str = '', model: str = '',
          project_id: Optional[str] = None, session_id: Optional[str] = None, cause: str = '',
          private: bool = False, housekeeping: bool = False, uses_model: bool = True,
          at: str = '') -> Run:
    why = {**_request_cause(), **{k: v for k, v in _why.get().items() if v}}
    row = _rows.clean({
        'run_id': uuid.uuid4().hex, 'kind': kind, 'provider': provider or 'unknown',
        'feature': feature or why.get('feature') or caller(), 'model': model or None,
        'project_id': project_id or why.get('project_id'), 'session_id': session_id,
        'cause': cause or why.get('cause'), 'incognito': private or why.get('private'),
        'housekeeping': housekeeping or why.get('housekeeping'), 'uses_model': uses_model,
        'started_at': at or now(), 'status': 'running', 'owner_pid': os.getpid(),
    })
    _write('insert', row)
    return Run(row)


def reveal(run: Run, identity: dict) -> None:
    """Name a row that was written private (chats: mc/run_ledger_chat.py)."""
    run.row.update(incognito=0)
    _write('reveal', run.run_id, identity)


@contextlib.contextmanager
def inside(run: Run) -> Iterator[None]:
    """A CLI started in this block belongs to `run`."""
    token = _current.set(run)
    try:
        yield
    finally:
        _current.reset(token)


def note_seen(provider: str, *, uses_model: bool) -> None:
    """A vendor CLI started outside any recorded run (spawn watch)."""
    why = {**_request_cause(), **{k: v for k, v in _why.get().items() if v}}
    at = now()
    row = _rows.clean({
        'run_id': uuid.uuid4().hex, 'kind': 'other' if uses_model else 'check',
        'feature': caller(), 'provider': provider, 'project_id': why.get('project_id'),
        'cause': why.get('cause'), 'incognito': why.get('private'), 'uses_model': uses_model,
        'started_at': at, 'status': 'seen', 'owner_pid': os.getpid(), 'source': 'spawn_watch',
    })
    _write('insert' if uses_model else 'check', row)


@contextlib.contextmanager
def record(*, provider: str, kind: str = 'text', **fields: Any) -> Iterator[Run]:
    if not enabled():
        yield Run({'run_id': '', 'provider': provider, 'off': True})
        return
    from mc import run_ledger_spawn_watch
    run_ledger_spawn_watch.install()
    outer = _current.get()
    if outer is not None and outer.provider == provider and not outer.closed:
        yield outer                       # the same call, seen from a layer below
        return
    run = start(provider=provider, kind=kind, **fields)
    token = _current.set(run)
    try:
        yield run
    except GeneratorExit:
        run.close('stopped')              # the reader of a stream went away
        raise
    except BaseException as e:
        run.close('failed', error_type=type(e).__name__)
        raise
    else:
        run.close('ok')
    finally:
        _current.reset(token)


def current() -> Optional[Run]:
    return _current.get()


# ── engines ──────────────────────────────────────────────────────────────────

TRACED_METHODS = ('oneshot', 'stream_text', 'describe_image')


def trace_engine(cls: type) -> None:
    """Wrap the text methods an engine class defines itself, so a new engine
    or a direct `runtime.oneshot()` cannot run unrecorded. Called from
    AgentRuntime.__init_subclass__."""
    for name in TRACED_METHODS:
        fn = cls.__dict__.get(name)
        if callable(fn) and not getattr(fn, '_run_ledger', False):
            setattr(cls, name, _traced_stream(fn) if inspect.isgeneratorfunction(fn) else _traced(fn))


def _finish_engine_run(run: Run, engine: Any, result: Any) -> None:
    if result is None:
        # Engines report failure as None plus `last_error`, whose text may
        # quote the answer: keep only its kind.
        why = str(getattr(engine, 'last_error', '') or '').lower()
        run.done(status='failed', error_type='timeout' if why.startswith('timeout') else
                 'not_started' if why.startswith('spawn failed') else 'engine_error')
    else:
        run.done(usage=getattr(result, 'usage', None))
    if not run.spawned and run.row.get('uses_model') and _watching():
        # The engine's CLI never ran (refused, missing, or moved to the paid
        # API, which has its own row): this one used nothing.
        run.done(status='not_started')


def _watching() -> bool:
    from mc import run_ledger_spawn_watch
    return run_ledger_spawn_watch.installed()


def _traced(fn: Callable) -> Callable:
    @functools.wraps(fn)
    def call(self, *args, **kwargs):
        with record(provider=getattr(self, 'name', ''), model=str(kwargs.get('model') or '')) as run:
            result = fn(self, *args, **kwargs)
            _finish_engine_run(run, self, result)
            return result
    call._run_ledger = True  # type: ignore[attr-defined]
    return call


def _traced_stream(fn: Callable) -> Callable:
    @functools.wraps(fn)
    def stream(self, *args, **kwargs):
        # Not `record()`: a generator's contextvars leak into its consumer
        # between two chunks, so the row is not made "current" here. The CLI
        # start is claimed by run_id instead.
        if not enabled():
            yield from fn(self, *args, **kwargs)
            return
        from mc import run_ledger_spawn_watch as watch
        watch.install()
        run = start(provider=getattr(self, 'name', ''), model=str(kwargs.get('model') or ''))
        inner = fn(self, *args, **kwargs)
        try:
            token = _current.set(run)
            try:
                first = next(inner, None)     # the CLI starts here
            finally:
                _current.reset(token)
            if first is not None:
                yield first
                run.done(usage=(yield from inner))
        except GeneratorExit:
            inner.close()
            run.close('stopped')
            raise
        except BaseException as e:
            run.close('failed', error_type=type(e).__name__)
            raise
        else:
            run.close('ok')
    stream._run_ledger = True  # type: ignore[attr-defined]
    return stream
