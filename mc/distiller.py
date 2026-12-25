"""Clayrune Skills Curation — Phase 4 Distiller (v2.1).

The cross-session learning observer. Reads the same .jsonl Scribe reads,
extracts multi-class signals (topics, preferences, explorations), counts
recurrence across sessions, and proposes artifacts (SKILL / UPDATE /
EXPLORATION / PREFERENCE) into ``data/skills/_proposed/`` for human review.

Design: ``docs/SKILLS_CURATION_PHASE4_SPEC_V2.md`` (DRAFT v2.1
post-committee-review 2026-05-27, revised 2026-05-29). The locked
learning definition this implements: ``learning is when the agent's
effective behavior changes over time, driven by experience, without
the human having to type the change``
(``<project memory dir>/decision_learning_definition.md``).

Best-effort posture (parent design + §2 principle 2): Distiller
failure NEVER breaks Scribe, MEMORY.md write, completion logging, or
the session lifecycle. Every entry point is wrapped in
``try/except: pass`` at the daemon-thread boundary; per-call failures
become structured telemetry, never raised.

Concurrency (§4.7–4.9):
  - Reads AND writes to ``_skill_stats.json`` go through
    ``_get_skill_stats_lock(project_id)``.
  - Cross-project aggregation walks lock-free with 3-retry parse
    (D3 ii Option B locked 2026-05-29).
  - Daemon-thread dispatch with non-blocking 2s semaphore acquire
    (D8: backpressure on the best-effort path).
  - Hard-kill recovery: signal commits before proposal-generate;
    outbox marker writes after successful artifact land (D7).

Sidecars live OUTSIDE DATA_DIR (project records dir) per the
load-bearing rule. ``_skill_stats.json`` and ``_skill_stats_summary.json``
ARE suffix-excluded in ``load_projects()`` because they're per-project
sidecars (flat-sidecar form: ``<pid>_skill_stats.json``).
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable, cast

from mc import run_ledger  # dac7c0e5: what each background call was for (stdlib-only leaf)
from mc import skill_stats_file as _stats_file  # ML8: unreadable is never "empty" (stdlib-only leaf)
from mc import distiller_readback_scan as _readback_scan  # ML25: the read-floor's scoped, stat-cached lister (stdlib-only leaf)
from mc import distill_pending as _distill_pending  # ML22: sessions waiting for a busy project's worker (stdlib-only leaf)
from mc import authority_paraphrase as _authority_paraphrase  # ML3: the authority guard's second, structural check (stdlib-only leaf)

# ── Injected helpers (set by register()) ─────────────────────────────────────

_data_root: Path | None = None        # data/projects/
_skills_root: Path | None = None      # data/skills/
_atomic_write_text: Callable[[Path, str], None] | None = None  # server._atomic_write_text
_scribe_call: Callable[[str, str, str], str] | None = None  # cheap-model wrapper
_text_transform = None                # memory._provider_transform seam
_resolve_model = None                 # memory._model_for_provider seam
_scribe_render_transcript: Callable[[Path], str] | None = None  # transcript renderer
_log = None                           # server._log
_load_project: Callable[[str], dict | None] | None = None
_load_agent_log = None
_save_project = None
_now_iso: Callable[[], str] | None = None
_config_get = None                    # CONFIG.get-equivalent (callable: key, default)
_get_per_project_semaphore = None     # parent design BoundedSemaphore cap=2


def register(*, data_root: Path, skills_root: Path,
             atomic_write_text, scribe_call, scribe_render_transcript,
             log, load_project, save_project, now_iso, config_get,
             get_per_project_semaphore, text_transform=None,
             resolve_model=None, load_agent_log=None):
    """Inject server helpers — called once at startup."""
    global _data_root, _skills_root, _atomic_write_text, _scribe_call
    global _text_transform, _resolve_model
    global _scribe_render_transcript, _log, _load_project, _save_project
    global _load_agent_log, _now_iso, _config_get, _get_per_project_semaphore
    _data_root = data_root
    _skills_root = skills_root
    _atomic_write_text = atomic_write_text
    _scribe_call = scribe_call
    _text_transform = text_transform
    _resolve_model = resolve_model
    _scribe_render_transcript = scribe_render_transcript
    _log = log
    _load_project = load_project
    _load_agent_log = load_agent_log
    _save_project = save_project
    _now_iso = now_iso
    _config_get = config_get
    _get_per_project_semaphore = get_per_project_semaphore


_CLAUDE_MODEL_ALIASES = frozenset({'haiku', 'sonnet', 'opus'})


def _provider_model(provider: str | None, config_key: str = 'distiller_model',
                    default: str = 'haiku') -> str:
    """Resolve a transform model without forwarding Claude tiers abroad."""
    provider = str(provider or '').strip().lower()
    if _resolve_model is not None:
        try:
            return str(_resolve_model(config_key, provider, default=default) or '')
        except Exception as e:
            _structured_log(f'model_resolve_error:provider={provider}:err={e!r}')
    if provider in ('', 'claude'):
        configured = _cfg(config_key, '')
        return str(configured or default)
    # No compatibility oracle means no invented foreign model context.
    return ''


def _model_call(provider: str | None, project: dict, model: str,
                instruction: str, body: str) -> str:
    """Call the selected provider, retaining legacy calls without context."""
    provider = str(provider or '').strip().lower()
    if not provider:
        if _scribe_call is None:
            raise RuntimeError('distiller model hook unavailable')
        return _scribe_call(model, instruction, body)
    if _text_transform is None:
        raise RuntimeError('provider transform unavailable')
    return str(_text_transform(
        provider, model, instruction, body,
        cwd=project.get('project_path') or None, effort='') or '')


def _authoritative_session_provider(project_id: str, sid: str) -> str | None:
    """Return the provider stamped on this session's durable agent-log row.

    Distiller runs after the live session may be gone.  It must not infer an
    engine from a global default or from the transcript filename; absent or
    malformed provenance therefore gates the model call.
    """
    if _load_agent_log is None:
        return None
    try:
        rows = _load_agent_log(project_id) or []
    except Exception as e:
        _structured_log(
            f'provider_context_unavailable:project_id={project_id}:sid={sid}:'
            f'reason=agent_log_error:{type(e).__name__}')
        return None
    matches = [r for r in rows if r.get('session_id') == sid]
    for row in matches:
        provider = str(row.get('provider') or '').strip().lower()
        if provider:
            return provider
    _structured_log(
        f'provider_context_unavailable:project_id={project_id}:sid={sid}:'
        'reason=missing_provider')
    return None


# ── Excluded sidecar suffixes (load-bearing — DATA_DIR pollution rule) ──────

# Single source of truth: load_projects() in server.py imports this constant
# (D9 + I2 + Seat 4 v2 Cond 6 closure). Any new sidecar added to data/projects/
# MUST be added here AND the parametric regression test
# tests/test_load_projects_sidecar_exclusions.py picks it up automatically.
EXCLUDED_SIDECAR_SUFFIXES = (
    '_agent_log.json',
    '_scribe_stats.json',
    '_skill_stats.json',
    '_skill_stats_summary.json',
    # NOTE: the signal cold-archive `*_skill_stats_archive.jsonl` is NOT
    # listed here — its .jsonl extension can never match load_projects()'s
    # `*.json` glob, and the exclusion test enforces that every entry in
    # this tuple is glob-matchable. If that glob ever widens, add it.
)


# ── Closed vocabulary (D1 closure — Seat 1 Cond 1+2) ─────────────────────────

# Verbs: actions an agent takes. Enriched 2026-05-29 from the last ~200
# commits of this codebase (Seat 1 sampling). Adding a verb here propagates
# via Stage 1 extraction; remove only after evidence it's never used.
VERBS = frozenset({
    'add', 'archive', 'audit', 'backfill', 'bake', 'bundle', 'build',
    'cleanup', 'configure', 'daemonize', 'debug', 'delete', 'deploy',
    'design', 'diagnose', 'document', 'edit', 'enable', 'enrich', 'expose',
    'extract', 'fix', 'gate', 'generate', 'harden', 'ignore', 'index',
    'inject', 'install', 'instrument', 'interpret', 'lint', 'materialize',
    'migrate', 'mint', 'monitor', 'normalize', 'package', 'paginate',
    'parse', 'pin', 'polish', 'preflight', 'propagate', 'propose', 'query',
    'rebrand', 'redact', 'refactor', 'register', 'remove', 'rename',
    'replace', 'research', 'restore', 'retry', 'revert', 'revoke', 'route',
    'run', 'schedule', 'scope', 'search', 'seed', 'send', 'ship', 'sign',
    'simplify', 'skip', 'sort', 'split', 'swap', 'sync', 'test', 'trace',
    'unify', 'update', 'validate', 'wire', 'write',
    # Added 2026-06-15 from vocab-miss telemetry (real recurring OOV verbs;
    # noise like 'no'/'brevity' deliberately excluded).
    'avoid', 'backtest', 'profile', 'recover', 'refresh', 'trim', 'verify',
    # Added 2026-07-15 from vocab-miss telemetry (loop-health top OOV verbs:
    # investigate ×11, detect/redirect/explore ×3, the rest ×2; ambiguous
    # tokens like 'cost'/'price' deliberately excluded — they're nouns in
    # every sampled phrase).
    'investigate', 'detect', 'redirect', 'explore', 'measure', 'optimize',
    'implement', 'authorize', 'resolve', 'condense',
})

# Nouns: things topics are ABOUT. Subsystem names (condense, scribe,
# distiller, hivemind, pair, mobile-pair, github-sync, project-sync) are
# NOUNS in v2.1 (D1 closure), not modifiers — they're routinely the
# grammatical noun of topics about them.
NOUNS = frozenset({
    'agent', 'alert', 'artifact', 'audit-log', 'auth', 'backlog', 'binding',
    'build', 'cache', 'callback', 'certificate', 'condense', 'config',
    'context', 'dashboard', 'dependency', 'deploy', 'diff', 'dispatch',
    'distiller', 'doc', 'endpoint', 'env-var', 'error', 'event', 'exception',
    'feature-flag', 'fingerprint', 'form', 'frontmatter', 'github-sync',
    'handler', 'hash', 'header', 'hivemind', 'hook', 'identity', 'incident',
    'indicator', 'integration', 'lock', 'log', 'marker', 'memory', 'message',
    'metadata', 'middleware', 'migration', 'mobile-pair', 'mode', 'model',
    'module', 'notification', 'output', 'package', 'pair', 'parser', 'path',
    'payload', 'permission', 'pipeline', 'plan', 'prompt', 'provider',
    'project-sync', 'push', 'queue', 'race', 'read-floor', 'record',
    'refresh', 'regex', 'render', 'report', 'request', 'resource',
    'response', 'route', 'schedule', 'schema', 'scope', 'scribe',
    'screenshot', 'script', 'secret', 'session', 'settings', 'sidecar',
    'signal', 'skill', 'sort-order', 'source', 'spec', 'state', 'status',
    'stream', 'suppression', 'table', 'target', 'telemetry', 'template',
    'terminal', 'test', 'threshold', 'throttle', 'timeout', 'token', 'tool',
    'transcript', 'transport', 'trigger', 'ui', 'update', 'upload', 'user',
    'validation', 'view', 'watermark', 'web', 'window', 'worker', 'workflow',
    'write',
    # Added 2026-06-15 from vocab-miss telemetry (real recurring OOV nouns;
    # noise like 'monday'/'before' deliberately excluded).
    'api', 'chat', 'css', 'fetch', 'filter', 'reducer',
    # Added 2026-07-15 from vocab-miss telemetry (loop-health top OOV nouns:
    # health ×7, cloudflare/entry/service ×6, query ×5, account/position/
    # gate ×4, tunnel ×3; project-specific tickers ('fmp','t2','v3') and
    # one-off nouns ('gambler','expert','pin') deliberately excluded).
    'health', 'cloudflare', 'entry', 'service', 'query', 'account',
    'position', 'gate', 'tunnel', 'exit', 'price', 'cost',
})

# Modifiers: surface narrowing ONLY (not subsystem names). A modifier
# answers "which implementation of X" not "which X".
MODIFIERS = frozenset({
    'mobile', 'desktop', 'ios', 'android', 'web', 'cli', 'server', 'client',
    'frontend', 'backend', 'agent-side', 'mc-side',
})


# ── Defaults (mirrored from v2.1 spec §11; overridden via CONFIG / project) ──

_DEFAULTS_GLOBAL = {
    'distiller_enabled_global': True,
    'distiller_cross_project_enabled': True,
    'distiller_model': '',                                # → haiku
    'distiller_window_days': 30,
    'distiller_cost_cap_tokens_per_project_per_day': 100000,
    'distiller_proposal_dedupe_days': 7,
    'distiller_cross_project_walk_debounce_session_count': 5,
    'distiller_cross_project_walk_debounce_seconds': 600,
    # Skill / preference proposals. Off (docs/LEARNING_PLAN_2026-12.md step 1):
    # explorations only. Nothing about promote / reject / readback depends on it.
    'distiller_write_lessons': False,
}

# The artifact kinds `distiller_write_lessons` gates.
_LESSON_KINDS = ('skill', 'preference')

_DEFAULTS_PER_PROJECT = {
    'distiller_mode': 'proposed',                         # off | proposed | auto
    'distiller_min_recurrence': 3,
    'distiller_max_topics_per_session': 3,
    'distiller_max_preferences_per_session': 3,
    'distiller_max_explorations_per_session': 3,
    'distiller_min_turns': 5,
    'distiller_skip_errors': True,
}


def _cfg(key, default=None):
    """Read a global config key, falling back to the v2.1 default."""
    if _config_get is None:
        return _DEFAULTS_GLOBAL.get(key, default)
    return _config_get(key, _DEFAULTS_GLOBAL.get(key, default))


def _write_lessons() -> bool:
    """True only for a real JSON `true`: a hand-edited string stays off."""
    return _cfg('distiller_write_lessons', False) is True


def _pcfg(project, key, default=None):
    """Read a per-project config key with v2.1 default fallback."""
    if project and key in project:
        return project[key]
    return _DEFAULTS_PER_PROJECT.get(key, default)


# ── Closed-vocabulary fingerprint (D2 closure — dual-layer, Option A) ────────

# Telemetry counters incremented by the fingerprint pure function.
# Counter names are stable strings used as _skill_stats.json keys.
# Extraction tail cap. Multi-MB session transcripts exceed haiku's
# context window; Scribe handles this via map-reduce at 350KB, but
# Distiller's "what happened here" extraction only needs the recent
# activity. Empirically the cheap-model call's wall time grows linearly
# above ~100KB and times out / errors around 250KB. 80KB (~20K tokens)
# gives the model plenty of context while staying well under the limit.
# Adds an `extraction_truncated` telemetry counter so operators can see
# how often truncation fires — sustained high rates mean the cap may
# want bumping if the cheap-model context grows.
EXTRACTION_TAIL_CHARS = 80_000

TELEM_VOCABULARY_MISS = 'vocabulary_miss'
TELEM_EXTRA_TOKENS_DROPPED = 'extra_tokens_dropped'
TELEM_WALK_SKIPPED_PROJECTS = 'walk_skipped_projects'
TELEM_SEMAPHORE_SKIP = 'distiller_semaphore_skip'
TELEM_SUPPRESSED_AFTER_GENERATE = 'distiller_suppressed_after_generate'


def fingerprint(phrase: str) -> tuple[str, str] | None:
    """Pure function. Returns (exact_hex, coarse_hex) or None on OOV.

    exact_hex is the positional ``verb-noun[-modifier]`` hash.
    coarse_hex is the order-insensitive bag-of-tokens hash. Both are
    16-char SHA-256 prefixes — long enough to avoid collision in
    realistic per-project corpora (~10⁴ fingerprints), short enough
    to read in logs.

    Parser handles two real-world wrinkles:
      1. **Multi-word nouns** (`mobile-pair`, `audit-log`, `github-sync`,
         `project-sync`, `read-floor`, `env-var`, `feature-flag`,
         `sort-order`). Greedy match: try 2-token noun first, fall back
         to 1-token.
      2. **Noun-as-modifier** (`fix-condense-timeout` — the cheap model
         qualifies one noun with another). The modifier slot accepts
         either MODIFIERS or NOUNS, so the second-noun qualifier is
         preserved instead of silently dropped.

    Returns None on:
      - verb not in VERBS (OOV verb)
      - no NOUN candidate from the remaining tokens (OOV noun)

    Over-emission beyond 3 tokens is tolerated: tokens[3:] are dropped
    and the caller can increment ``extra_tokens_dropped`` telemetry.
    """
    if not phrase:
        return None
    parts = phrase.strip().lower().split('-')
    if not parts or not parts[0]:
        return None
    # Tolerate over-emission (I1 — Seat 1 Cond 4)
    parts = parts[:4]  # 4 to give multi-word nouns room before truncation
    verb = parts[0]
    if verb not in VERBS:
        return None
    remaining = parts[1:]
    # Greedy noun match: try 2-token compound first, then 1-token
    noun = None
    noun_len = 0
    if len(remaining) >= 2:
        candidate = f"{remaining[0]}-{remaining[1]}"
        if candidate in NOUNS:
            noun = candidate
            noun_len = 2
    if noun is None and remaining and remaining[0] in NOUNS:
        noun = remaining[0]
        noun_len = 1
    if noun is None:
        return None
    remaining = remaining[noun_len:]
    # Modifier slot — accept MODIFIERS OR NOUNS (cheap models qualify nouns
    # with other nouns). Unknown tokens silently dropped.
    modifier = ''
    if remaining:
        cand = remaining[0]
        if cand in MODIFIERS or cand in NOUNS:
            modifier = cand
    # Exact: positional, ordering-sensitive
    exact_canon = f"{verb}-{noun}"
    if modifier:
        exact_canon = f"{exact_canon}-{modifier}"
    exact = hashlib.sha256(exact_canon.encode('utf-8')).hexdigest()[:16]
    # Coarse: set-based, slot-insensitive — collapses slot-order variance
    # (modifier-noun swap, etc.). Verb-choice variance is NOT collapsed
    # by design; that's handled at extraction time by the closed vocab.
    tokens = sorted(t for t in (verb, noun, modifier) if t)
    coarse_canon = '-'.join(tokens)
    coarse = hashlib.sha256(coarse_canon.encode('utf-8')).hexdigest()[:16]
    return (exact, coarse)


# ── Per-project leaf lock (mirrors _get_mem_write_lock) ──────────────────────

_skill_stats_locks: dict[str, threading.Lock] = {}
_skill_stats_locks_guard = threading.Lock()


def _get_skill_stats_lock(project_id: str) -> threading.Lock:
    """Per-project leaf lock for _skill_stats.json + _skill_stats_summary.json.

    Reads AND writes go through this lock per the §4.7 RMW contract
    (Seat 3 v1.1 Cond 8 closure carried into v2.1). Held for the full
    read-decide-write span; never around model calls.

    NON-REENTRANT (plain Lock): do NOT call any helper that re-acquires this
    lock — e.g. _increment_counter / _write_skill_stats-via-_increment — while
    already inside a `with _get_skill_stats_lock(...)` block; the same thread
    will self-deadlock and wedge every other consumer of this project's lock
    (dispatch's exploration_read_floor, the scheduler loop). See 2026-06-15.
    """
    with _skill_stats_locks_guard:
        lk = _skill_stats_locks.get(project_id)
        if lk is None:
            lk = threading.Lock()
            _skill_stats_locks[project_id] = lk
    return lk


# ── _skill_stats.json schema + I/O ────────────────────────────────────────────

# Schema:
# {
#   "_updated": "<iso8601>",
#   "signals": [
#     {"sid": "<sid>", "ts": "<iso>", "scope_tag": "...",
#      "kind": "topic|preference|exploration",
#      "exact": "<hash>", "coarse": "<hash>",
#      "phrase": "<verb-noun-modifier>",
#      "summary": "...",         # preferences only
#      "evidence_quote": "...",  # preferences only
#      "question": "...",        # explorations only
#      "paths_tried": [...],     # explorations only
#      "outcome": "...",         # explorations only
#      "tools_used": [...]       # explorations only
#     }, ...
#   ],
#   "suppressions": {
#     # key: f"{exact}:{kind}"  (D6 — Seat 2/3 convergence)
#     "<exact>:<kind>": {"decided_at": "<iso>", "decision": "no|later",
#                        "wait_until_recurrence": <N>}
#   },
#   "outbox": {
#     # key: f"{exact}:{kind}" (D7 — Seat 3 Cond 4)
#     "<exact>:<kind>": {"last_proposed_at": "<iso>", "last_proposed_path": "..."}
#   },
#   "counters": {
#     "vocabulary_miss": <N>, "extra_tokens_dropped": <N>,
#     "walk_skipped_projects": <N>, ...
#   },
#   "cost": {"<YYYY-MM-DD>": <tokens>},
#   "cap_hits": <N>,
#   "cap": <int>,                 # active per-project cap (I4)
#   "last_walk_ts": "<iso>",       # cross-project walk debounce
#   "last_walk_session_count": <N>
# }


# Required-hook/path casts below express register()'s startup precondition;
# keep the None sentinels and existing pre-registration failure behavior.
def _skill_stats_path(project_id: str) -> Path:
    """Flat sidecar form (D9): data/projects/<pid>_skill_stats.json."""
    return cast(Path, _data_root) / f'{project_id}_skill_stats.json'


def _skill_stats_summary_path(project_id: str) -> Path:
    return cast(Path, _data_root) / f'{project_id}_skill_stats_summary.json'


def _read_skill_stats(project_id: str) -> dict:
    """Read under lock. The empty schema when there is NO file.

    Raises `SkillStatsUnreadable` when the file is there and cannot be used
    (ML8). It used to answer the empty schema for that too, "preserving file
    untouched", and every caller that writes is a read-modify-write, so the
    next counter bump saved the empty schema over every recorded "no". A
    caller that only reads decides its own fail-closed answer; a caller that
    writes uses `_read_skill_stats_for_update`. Rule: `mc/skill_stats_file.py`.
    """
    data = _stats_file.load(_skill_stats_path(project_id), log=_log)
    return _empty_stats() if data is None else data


def _read_skill_stats_for_update(project_id: str) -> dict:
    """`_read_skill_stats` for a read-modify-write: caller MUST hold
    `_get_skill_stats_lock` and is about to `_write_skill_stats`.

    A corrupt file is moved aside (kept byte for byte, logged) and the empty
    schema returned. A file that could not be READ, or could not be moved,
    raises: the write must not happen, the file may be good.
    """
    try:
        return _read_skill_stats(project_id)
    except _stats_file.SkillStatsUnreadable as e:
        _stats_file.start_fresh_after(e, log=_log)
        return _empty_stats()


def _empty_stats() -> dict:
    return {
        '_updated': None,
        'signals': [],
        'suppressions': {},
        'outbox': {},
        'counters': {},
        'vocab_misses': [],
        'cost': {},
        'cap_hits': 0,
        'cap': 0,
        'last_walk_ts': None,
        'last_walk_session_count': 0,
    }


def _write_skill_stats(project_id: str, stats: dict) -> None:
    """Atomic write — caller MUST hold _get_skill_stats_lock."""
    stats['_updated'] = _now_iso() if _now_iso else ''
    p = _skill_stats_path(project_id)
    cast(Callable[[Path, str], None], _atomic_write_text)(
        p, json.dumps(stats, indent=2, ensure_ascii=False))


def _increment_counter(project_id: str, key: str, n: int = 1) -> None:
    """Best-effort counter bump. Acquires lock; never raises.

    Error/skip-class counters also stamp `counters_last[key]` with the bump
    time. Lifetime counters alone can't answer "is this still bleeding, or is
    it a six-week-old backlog?" (the 2026-07-15 revisit found 121 extraction
    errors with no way to tell) — the timestamp makes every error counter
    self-dating at the cost of one small dict.
    """
    _increment_counters(project_id, {key: n})


def _increment_counters(project_id: str, deltas: dict[str, int]) -> None:
    """`_increment_counter` for several keys in ONE locked read and ONE
    rewrite of the sidecar. Same contract: best-effort, never raises.

    ML25: a bump is a full parse and a full atomic rewrite of the sidecar
    (29 ms on a 2.9 MB file), so a caller with several counters to move at
    once (the exploration read-floor, at every dispatch) must not pay that
    once per key, let alone once per item it is counting.
    """
    deltas = {k: n for k, n in deltas.items() if n > 0}
    if not deltas:
        return
    try:
        with _get_skill_stats_lock(project_id):
            stats = _read_skill_stats_for_update(project_id)
            # An empty file is a valid sidecar and reads as {} (no 'counters').
            counters = stats.setdefault('counters', {})
            for key, n in deltas.items():
                counters[key] = int(counters.get(key, 0)) + n
                if ('error' in key or 'skip' in key or 'refuse' in key):
                    stats.setdefault('counters_last', {})[key] = (
                        _now_iso() if _now_iso else '')
            _write_skill_stats(project_id, stats)
    except _stats_file.SkillStatsUnreadable:
        pass  # logged once by the reader; a bump is not worth a line per dispatch
    except Exception as e:
        if _log:
            _log(f"[distiller] counter bump {sorted(deltas)!r} failed for "
                 f"{project_id}: {e}")


_VOCAB_MISS_CAP = 100  # per-project ring buffer of dropped-phrase samples


def _vocab_oov(phrase: str) -> tuple[str, str]:
    """Why did `phrase` fail fingerprinting? Mirrors fingerprint()'s parser to
    name the offending token, so loop-health can show WHICH vocab to add.

    Returns (reason, token): reason ∈ {'empty', 'oov_verb', 'oov_noun'}.
    Only meaningful when fingerprint(phrase) is None (the caller's guard)."""
    parts = [p for p in (phrase or '').strip().lower().split('-') if p][:4]
    if not parts:
        return ('empty', '')
    verb = parts[0]
    if verb not in VERBS:
        return ('oov_verb', verb)
    remaining = parts[1:]
    if len(remaining) >= 2 and f"{remaining[0]}-{remaining[1]}" in NOUNS:
        return ('ok', '')          # unreachable when fp is None — defensive
    if remaining and remaining[0] in NOUNS:
        return ('ok', '')
    return ('oov_noun', remaining[0] if remaining else '')


def _record_vocab_miss(project_id: str, phrase: str) -> None:
    """Counter bump + a capped sample of the dropped phrase and its OOV reason.

    The lifetime `vocabulary_miss` counter only said HOW MANY phrases the closed
    vocab dropped; this records WHICH ones (and which token failed) so the vocab
    can be grown from real misses instead of guesswork. Best-effort, never raises.
    """
    reason, token = _vocab_oov(phrase)
    try:
        with _get_skill_stats_lock(project_id):
            stats = _read_skill_stats_for_update(project_id)
            counters = stats.setdefault('counters', {})
            counters[TELEM_VOCABULARY_MISS] = \
                int(counters.get(TELEM_VOCABULARY_MISS, 0)) + 1
            misses = stats.setdefault('vocab_misses', [])
            misses.append({
                'ts': _now_iso() if _now_iso else '',
                'phrase': (phrase or '')[:80],
                'reason': reason, 'token': (token or '')[:40],
            })
            if len(misses) > _VOCAB_MISS_CAP:
                del misses[:-_VOCAB_MISS_CAP]   # keep newest N
            _write_skill_stats(project_id, stats)
    except _stats_file.SkillStatsUnreadable:
        pass  # logged once by the reader
    except Exception as e:
        if _log:
            _log(f"[distiller] vocab-miss record failed for {project_id}: {e}")
    _structured_log(
        f"vocab_miss:project_id={project_id}:reason={reason}:"
        f"token={token}:phrase={phrase}")


def _structured_log(line: str) -> None:
    """Emit a structured log line for operator observability. Never raises."""
    if _log:
        try:
            _log(f"[distiller] {line}")
        except Exception:
            pass


# ── Kill-switch gate (D6 enumeration — §4.6) ─────────────────────────────────

# Enumerated entry points. Unit test
# tests/test_distiller_kill_switch.py asserts every code path
# that touches Distiller state routes through _distiller_should_proceed.
ENTRY_POINTS = frozenset({
    'session_end_extract',     # _distill_extract_and_aggregate
    'proposal_generate',       # per-kind renderers
    'cross_project_aggregate', # _distill_cross_project_aggregate
    'record_push',             # POST /distiller/record-push from in-session
    'auto_promote',            # Phase 5 (stubbed; gate still enforced)
    'dispatch_hint',           # Phase 6 (stubbed; gate still enforced)
})


def _distiller_should_proceed(project_id: str, entry_point: str,
                              session: dict | None = None) -> bool:
    """Single kill-switch gate. Per parent design Cond 10 v2 — no entry
    point may inline its own check. Every Distiller-touching call site
    routes through here.

    Order: cheap → expensive. Master kill is one dict lookup; per-entry
    gates are also dict lookups; session-flag check requires the session.
    """
    if entry_point not in ENTRY_POINTS:
        # Defensive: a future contributor adding a new entry point without
        # registration fails loudly here. Caller treats this as 'gated off'.
        if _log:
            _log(f"[distiller] unknown entry_point={entry_point!r}; gating OFF")
        return False
    if not _cfg('distiller_enabled_global', True):
        return False
    if entry_point == 'cross_project_aggregate':
        if not _cfg('distiller_cross_project_enabled', True):
            return False
    project = _load_project(project_id) if _load_project else None
    if project is None:
        return False
    if _pcfg(project, 'distiller_mode', 'proposed') == 'off':
        return False
    if session is not None:
        if session.get('incognito') or session.get('housekeeping'):
            return False
        # Off the record by the durable registry too (a forgotten chat, or an
        # incognito one revived without its flag). Fails closed.
        from mc import off_record as _off_record
        if _off_record.is_off_record(session):
            return False
    return True


# ── Extraction prompt (§4.1 with D4 K-caps) ──────────────────────────────────

def _extraction_prompt(project_id: str, project: dict) -> str:
    """Build the extraction prompt. Vocabulary is embedded; caps are per-project.

    The prompt is the inverse of mc-distill (which asks 'is this worth
    bottling?'). Phase 4 asks 'what happened here?' — a narrow objective
    extraction. The cross-session aggregator (§4.2) is what filters for
    recurrence and decides whether to propose.
    """
    max_topics = _pcfg(project, 'distiller_max_topics_per_session', 3)
    max_prefs = _pcfg(project, 'distiller_max_preferences_per_session', 3)
    max_expl = _pcfg(project, 'distiller_max_explorations_per_session', 3)
    verbs_str = ', '.join(sorted(VERBS))
    nouns_str = ', '.join(sorted(NOUNS))
    mods_str = ', '.join(sorted(MODIFIERS))
    if not _write_lessons():
        return _exploration_only_prompt(max_expl, verbs_str, nouns_str, mods_str)
    return (
        "You are the Phase 4 Distiller extraction model. You read a rendered "
        "session transcript and emit a JSON object describing what topics, "
        "preferences, and explorations occurred. You are NOT an agent: no "
        "tools, no writes, no prose, no markdown fences. Return ONLY a JSON "
        "object.\n\n"
        "OUTPUT SCHEMA (exact keys):\n"
        '{"scope_tag": "cross-project"|"project-specific"|"ambiguous",\n'
        ' "signals": {\n'
        '   "topics": [{"phrase": "<verb>-<noun>[-<modifier>]", '
        '"summary": "<one-line: what this work was>", '
        '"problem": "<the triggering symptom/condition a future agent would '
        'SEE — observable, not session-bound>", '
        '"resolution": "<what resolved it: concrete steps / the procedure / '
        'the gotcha, not a paraphrase of what happened>"}, ...],\n'
        '   "preferences": [{"phrase": "<verb>-<noun>[-<modifier>]", '
        '"summary": "<one-line>", "evidence_quote": "<verbatim quote>"}, ...],\n'
        '   "explorations": [{"phrase": "<verb>-<noun>[-<modifier>]", '
        '"question": "<what was being investigated>", '
        '"paths_tried": ["<path1>", ...], "outcome": "<what worked + why>", '
        '"tools_used": ["WebSearch", "WebFetch", "Grep", ...]}, ...]\n'
        " }}\n\n"
        f"CAPS — emit AT MOST {max_topics} topics, {max_prefs} preferences, "
        f"{max_expl} explorations. Force yourself to choose the most salient "
        "in each class. For TOPICS specifically, PREFER ones where a concrete "
        "problem was observed AND resolved (these become skills) over purely "
        "navigational work — a topic with a real problem+resolution is worth "
        "more than three bare labels.\n\n"
        "CLOSED VOCABULARY — every `phrase` field MUST match the form "
        "`<verb>-<noun>[-<modifier>]` where:\n"
        f"  verbs: {verbs_str}\n"
        f"  nouns: {nouns_str}\n"
        f"  modifiers (optional): {mods_str}\n"
        "Do NOT invent verbs, nouns, or modifiers — out-of-vocabulary "
        "phrases will be discarded.\n\n"
        "GRANULARITY:\n"
        "  - FLOOR: do NOT emit at language level (`edit-source`), "
        "session-symptom level (`fix-error`), or project-name level.\n"
        "  - CEILING: emit at the level of a thing a future skill could be "
        "about: a subsystem invariant, a recurring workflow, a gotcha class, "
        "a diagnostic procedure.\n"
        "  - GOOD: `fix-condense-timeout`, `gate-skill-distiller`, "
        "`debug-pair-mobile`, `validate-config`.\n"
        "  - BAD: `python-code` (language level), `edited-line-1158` "
        "(symptom level), `mission-control-work` (project level), `fix-bug` "
        "(too vague).\n\n"
        "SCOPE TAG — default `cross-project`. Narrow to `project-specific` "
        "ONLY when the evidence references project-local files, paths, "
        "configs, or services not shared across projects. Use `ambiguous` "
        "when you genuinely cannot tell.\n\n"
        "TOPICS — the `phrase` is a closed-vocab fingerprint used to COUNT "
        "recurrence; `summary`/`problem`/`resolution` are the procedural "
        "content a future SKILL.md is built from. Make problem + resolution "
        "CONCRETE and recognition-bound: problem = what the agent would "
        "observe (an error string, a symptom, a file/condition), resolution = "
        "the actual steps or invariant that fixed it (so a future agent can "
        "act, not just read a label). WORKED EXAMPLE of a good topic object:\n"
        '  {"phrase": "fix-condense-timeout", '
        '"summary": "condense agent timed out on large MEMORY.md", '
        '"problem": "structured condense returns empty + logs '
        '`condense timeout after 14 turns` when MEMORY.md exceeds ~20KB", '
        '"resolution": "raise condense_threshold_kb OR switch condense_mode to '
        '`structured`; the agent path corrupts the managed region past 14 '
        'turns — check the wm: watermark survived"}\n'
        "That problem is an observable a future agent recognizes; that "
        "resolution is an actionable procedure. Aim for THAT, not "
        '`{"problem": "condense was slow", "resolution": "fixed it"}`. If a '
        "topic was purely navigational with no problem/fix, leave "
        "problem/resolution as empty strings — recurrence alone still tracks "
        "it, and the skill renderer will refuse cleanly rather than fabricate "
        "a procedure. Do NOT pad empty topics with vague filler to look "
        "complete; an honest empty resolution is better than a fabricated one.\n\n"
        "PREFERENCES — only emit when the user expressed a behavioral "
        "preference, correction, confirmation, or constraint. "
        "`evidence_quote` MUST be a verbatim user-message substring. If "
        "the user didn't express a preference, return empty list.\n\n"
        + _EXPLORATION_EXTRACTION_RULE +
        "REFUSE PATH — empty session, gibberish, or nothing salient: "
        'return `{"scope_tag": "ambiguous", "signals": {"topics": [], '
        '"preferences": [], "explorations": []}}`. Padding noise is worse '
        "than silence."
    )


def _exploration_only_prompt(max_expl, verbs_str: str, nouns_str: str,
                             mods_str: str) -> str:
    """The extraction prompt with `distiller_write_lessons` off: the same one
    call, asking for explorations alone (no topics, no preferences)."""
    return (
        "You are the Phase 4 Distiller extraction model. You read a rendered "
        "session transcript and emit a JSON object describing what "
        "explorations occurred. You are NOT an agent: no tools, no writes, no "
        "prose, no markdown fences. Return ONLY a JSON object.\n\n"
        "OUTPUT SCHEMA (exact keys):\n"
        '{"scope_tag": "cross-project"|"project-specific"|"ambiguous",\n'
        ' "signals": {\n'
        '   "explorations": [{"phrase": "<verb>-<noun>[-<modifier>]", '
        '"question": "<what was being investigated>", '
        '"paths_tried": ["<path1>", ...], "outcome": "<what worked + why>", '
        '"tools_used": ["WebSearch", "WebFetch", "Grep", ...]}, ...]\n'
        " }}\n\n"
        f"CAPS — emit AT MOST {max_expl} explorations.\n\n"
        "CLOSED VOCABULARY — every `phrase` field MUST match the form "
        "`<verb>-<noun>[-<modifier>]` where:\n"
        f"  verbs: {verbs_str}\n"
        f"  nouns: {nouns_str}\n"
        f"  modifiers (optional): {mods_str}\n"
        "Do NOT invent verbs, nouns, or modifiers — out-of-vocabulary "
        "phrases will be discarded.\n\n"
        "SCOPE TAG — default `cross-project`. Narrow to `project-specific` "
        "ONLY when the evidence references project-local files, paths, "
        "configs, or services not shared across projects. Use `ambiguous` "
        "when you genuinely cannot tell.\n\n"
        + _EXPLORATION_EXTRACTION_RULE +
        "REFUSE PATH — empty session, gibberish, or nothing salient: "
        'return `{"scope_tag": "ambiguous", "signals": {"explorations": []}}`. '
        "Padding noise is worse than silence."
    )


_EXPLORATION_EXTRACTION_RULE = (
    "EXPLORATIONS — only emit when the agent performed substantive "
    "external research (WebSearch / WebFetch / multi-step Grep across "
    "unfamiliar subsystems / explicit alternatives comparison). "
    "`question`, `paths_tried`, `outcome` are all required when emitted. "
    "If the session had no substantive exploration, return empty list.\n\n"
)


# ── Per-kind generation prompts (§4.3, §4.4, §4.5 with D5 elements 6+7) ──────

_SKILL_PROMPT_PREAMBLE = (
    "You are the Phase 4 SKILL.md proposal generator. You receive aggregated "
    "evidence from N recurring sessions touching the same pattern. Output a "
    "complete SKILL.md ready to land in `data/skills/_proposed/`. No prose "
    "outside the SKILL.md body; no markdown fences around the whole output.\n\n"
    "REQUIRED ELEMENTS:\n"
    "  1. **TRIGGER phrasing in description** — `TRIGGER when <observable "
    "symptom / file / error / screenshot characteristic>`. Element 7 below "
    "amplifies this: a future agent must recognize the trigger from incoming "
    "context, not from re-reading the original debug.\n"
    "  2. **Operating procedure, not summary** — `do this, then this, then "
    "this` framing. Extract steps, don't paraphrase what happened.\n"
    "  3. **Body budget ≤120 lines.** Tight, scannable, no padding.\n"
    "  4. **At least one verbatim observation quote** from the evidence. "
    "Prevents context drift.\n"
    "  5. **REFUSE path** — if the N observations are too heterogeneous to "
    "form one coherent skill, output exactly `REFUSE` and nothing else.\n"
    "  6. **Anti-patterns section (if applicable)** — if the evidence "
    "contains failed-approach observations (`tried X, didn't work` "
    "patterns), include them under an `## Anti-patterns` heading. The most "
    "useful skills tell future agents what to STOP doing.\n"
    "  7. **Recognition-test phrasing** — the TRIGGER must describe what the "
    "agent SEES that maps to the skill. Bad: `TRIGGER when debugging X`. "
    "Good: `TRIGGER when the user reports <observable> AND <observable> in "
    "<observable>`. Pattern-bound, not session-bound.\n\n"
    "EVIDENCE FIELDS — each session carries `problem` (the observable that "
    "should drive your TRIGGER) and `resolution` (the steps that become your "
    "operating procedure). Synthesize across the N sessions; do not transcribe "
    "one. If `problem`/`resolution` are absent or too thin across the evidence "
    "to form a real procedure, take the REFUSE path — a recurring label alone "
    "is not a skill."
)

_EXPLORATION_PROMPT_PREAMBLE = (
    "You are the Phase 4 EXPLORATION.md generator. You receive a single "
    "session's exploration record and output a complete EXPLORATION.md. "
    "Single-shot retention — no recurrence gating. Body shape:\n\n"
    "  # <Question being investigated>\n\n"
    "  ## Paths tried\n  - <path>: <result>\n\n"
    "  ## What worked\n  <answer + why>\n\n"
    "  ## What didn't work\n  <dead-ends — explicitly named so future "
    "agents skip them>\n\n"
    "  ## When this applies\n  <one-line recognition condition>\n\n"
    "REFUSE PATH: if the exploration was trivial or didn't actually try "
    "alternatives, output `REFUSE`."
)

_PREFERENCE_PROMPT_PREAMBLE = (
    "You are the Phase 4 PREFERENCE.md generator. You receive verbatim user "
    "quotes expressing a preference and output a PREFERENCE.md ready to promote "
    "into feedback memory. A SINGLE clearly-stated preference is enough — "
    "recurrence is NOT required (it is a confidence signal only; the human "
    "approves at promotion, which is the quality gate). Body shape mirrors "
    "the existing feedback_*.md files:\n\n"
    "  # <The preference, as a one-line rule>\n\n"
    "  ## Why (the underlying reason, if observable)\n  <extracted reason>\n\n"
    "  ## How to apply\n  <when this preference kicks in>\n\n"
    "  ## Evidence\n  - Session <sid> (<ts>): \"<verbatim quote>\"\n\n"
    "Output ONLY the markdown body — do NOT wrap it in ``` code fences.\n\n"
    "PROMOTION TARGET — `suggested_target` is NOT set at extraction time "
    "(I3 closure). The promotion UI offers feedback_memory (default), "
    "project CLAUDE.md, or global SKILL.md.\n\n"
    "REFUSE PATH: output `REFUSE` ONLY if the quotes do not express a "
    "preference at all — e.g. a delegatory aside (\"your call\"), a one-off "
    "factual note, or noise. Do NOT refuse merely because a preference was "
    "observed only once; a clear one-time preference is valid."
)

# Reframe prompt (FIX 2a — exploration→skill bridge). Unlike _SKILL_PROMPT_
# PREAMBLE (which aggregates N recurring topic signals), this takes ONE
# human-selected EXPLORATION and INVERTS its past-tense Q&A into a forward-
# looking recognize→act procedure. This is the sanctioned form of the
# exploration→skill path — the naive "promote the exploration body as-is"
# version was tested and rejected 2026-06-06 (question-shaped junk skills).
# The reframe + a strict REFUSE bar is what makes it not that.
_REFRAME_EXPLORATION_TO_SKILL_PREAMBLE = (
    "You are the Phase 4 exploration→skill REFRAME generator. You receive ONE "
    "past EXPLORATION record — a diagnostic Q&A: a question that was "
    "investigated, the paths tried, and what worked. A human has judged this "
    "exploration worth turning into a reusable SKILL. REFRAME it — do NOT "
    "transcribe it — into a forward-looking operating procedure.\n\n"
    "CRITICAL — a skill is NOT a question. The exploration asks 'why did X "
    "happen?'; the skill answers 'when you SEE <observable>, do <procedure>'. "
    "Invert the framing: past-tense finding → present-tense recognition + "
    "action. If you cannot invert it (no reusable recognize→act pattern "
    "exists), REFUSE.\n\n"
    "REQUIRED ELEMENTS:\n"
    "  1. **Frontmatter block, exactly this shape** — both fields required, "
    "the `---` fences included, and nothing else inside them:\n"
    "     ---\n"
    "     name: <kebab-case-name>\n"
    "     description: TRIGGER when <observable symptom / file / error / "
    "condition a future agent will SEE in incoming context>\n"
    "     ---\n"
    "     The trigger must be recognizable WITHOUT re-reading this "
    "exploration. Do not put the name or description anywhere else "
    "(no restating them as a body heading).\n"
    "  2. **Operating procedure** — `do this, then this` steps distilled from "
    "what worked. Not a narrative of what happened.\n"
    "  3. **## Anti-patterns** — the dead-ends from 'paths tried' that did NOT "
    "work, named explicitly so a future agent skips them. This is the highest-"
    "value part of a reframed exploration.\n"
    "  4. **Body ≤120 lines**, tight and scannable. No prose outside the "
    "SKILL.md; no markdown fences around the whole output.\n\n"
    "REFUSE PATH — output exactly `REFUSE` and nothing else if the exploration "
    "is a one-off factual lookup with no reusable procedure, was trivial, or is "
    "so instance-specific that no future agent would recognize the trigger. A "
    "finding is not automatically a skill — err toward REFUSE. Only reframe "
    "when there is a genuine recognize→act procedure a future agent could "
    "follow."
)


# ── Lifecycle: extract → aggregate → render → write ──────────────────────────

# Per-project guard preventing concurrent Distiller fans-out on the same
# session (mirrors _scribing_projects discipline).
_distilling_projects: set[str] = set()
_distilling_guard = threading.Lock()
# Sessions that ended while their project's worker was busy (ML22). Read and
# written only under `_distilling_guard`; see mc/distill_pending.py.
_pending_sessions = _distill_pending.PendingSessions()


def _distill_extract_and_aggregate(project_id: str, sid: str,
                                   jsonl_path: str | None,
                                   unattended: bool = False, *,
                                   incognito: bool = False,
                                   housekeeping: bool = False) -> None:
    """Daemon-thread entry point. Wrapped in blanket try/except — best-effort.

    Dispatched from server._write_session_memory via
    threading.Thread(daemon=True). Failure NEVER breaks Scribe or
    completion. Per §4.8: signal commits BEFORE proposal-generate
    (Option A); outbox marker writes AFTER successful artifact land
    (D7 — Seat 3 Cond 4 extension).

    `unattended` marks a session no human watched (a steward cycle). It is
    recorded on every evidence signal this session produces and propagates to
    the artifact's `origin:` frontmatter, so the read-floor can refuse to feed
    unattended-authored artifacts back into unattended consumers. See
    _UNATTENDED_LOOP_RULE.

    `incognito` and `housekeeping` are the session's own flags (S4.4). The
    kill-switch gate is handed them as they are; it used to be handed two
    typed-in False values and to rely on the caller having filtered both.

    One worker per project. A session that ends while the project's worker is
    busy is queued and distilled by that worker when it is free (ML22); it
    used to be counted `skipped_reentrant` and dropped. That counter now means
    what it says: a queued session pushed out of a full queue.
    """
    _structured_log(f"outer_entered:project_id={project_id}:sid={sid[:12]}:"
                    f"jsonl_path={'set' if jsonl_path else 'none'}")
    try:
        # Per-project re-entrancy guard
        with _distilling_guard:
            busy = project_id in _distilling_projects
            dropped = None
            if busy:
                dropped = _pending_sessions.push(
                    project_id, sid, (jsonl_path, unattended, incognito, housekeeping))
            else:
                _distilling_projects.add(project_id)
        if busy:
            _structured_log(
                f"outer_queued_reentrant:project_id={project_id}:sid={sid[:12]}")
            _increment_counter(project_id, 'queued_reentrant')
            if dropped is not None:
                _structured_log(
                    f"outer_skip_reentrant:project_id={project_id}:"
                    f"sid={str(dropped)[:12]}:reason=queue_full")
                _increment_counter(project_id, 'skipped_reentrant')
            return
    except Exception as e:
        _structured_log(
            f"daemon_thread_exception:project_id={project_id}:sid={sid}:err={e!r}"
        )
        _increment_counter(project_id, 'daemon_thread_exception')
        return
    job: tuple[str, Any] | None = (sid, (jsonl_path, unattended, incognito, housekeeping))
    try:
        while job is not None:
            _distill_one_session(project_id, job[0], job[1][0],
                                 unattended=bool(job[1][1]),
                                 incognito=bool(job[1][2]),
                                 housekeeping=bool(job[1][3]))
            # The look at the queue and the release of the project happen
            # under one lock, so a session cannot be queued after the last look.
            with _distilling_guard:
                job = _pending_sessions.pop(project_id)
                if job is None:
                    _distilling_projects.discard(project_id)
    finally:
        if job is not None:
            with _distilling_guard:
                _distilling_projects.discard(project_id)


@run_ledger.caused_by(
    lambda project_id, sid, *_a, **_k: {'cause': f'session:{sid}', 'project_id': project_id})
def _distill_one_session(project_id: str, sid: str, jsonl_path: str | None,
                         unattended: bool = False, *,
                         incognito: bool = False,
                         housekeeping: bool = False) -> None:
    """One session through the Distiller, under its own run-ledger cause.
    Never raises: a failure is logged and counted, and the worker goes on to
    the next queued session."""
    try:
        _distill_extract_and_aggregate_inner(project_id, sid, jsonl_path,
                                             unattended=unattended,
                                             incognito=incognito,
                                             housekeeping=housekeeping)
    except Exception as e:
        _structured_log(
            f"daemon_thread_exception:project_id={project_id}:sid={sid}:err={e!r}"
        )
        _increment_counter(project_id, 'daemon_thread_exception')


def _transcript_stem(jsonl_path) -> str:
    """The transcript id a `.jsonl` path names ('' when there is none)."""
    try:
        return Path(jsonl_path).stem if jsonl_path else ''
    except (TypeError, ValueError):
        return ''


def _session_went_off_record(sid: str, jsonl_path) -> bool:
    """The gate asked again after a model call. `_distiller_should_proceed`
    runs before the extraction call; that call takes minutes and holds no
    lock, so a Forget can land inside it. Fails closed (mc/off_record.py)."""
    from mc import off_record as _off_record
    return _off_record.is_off_record(
        {'session_id': sid, 'claude_session_id': _transcript_stem(jsonl_path)})


def _on_record_signals(signals: list[dict]) -> list[dict]:
    """`signals` without those of an off-the-record session (a forgotten
    chat's stored signals must never feed a proposal). Fails closed: with the
    registry unreadable nothing is known to be safe and [] comes back."""
    from mc import off_record as _off_record
    return _off_record.on_record_signals(signals)


def _distill_extract_and_aggregate_inner(project_id: str, sid: str,
                                         jsonl_path: str | None,
                                         unattended: bool = False, *,
                                         incognito: bool = False,
                                         housekeeping: bool = False) -> None:
    """Inner: kill-switch gate → semaphore → extract → aggregate →
    per-kind generate → cross-project pass."""
    _structured_log(f"inner_entered:project_id={project_id}:sid={sid[:12]}")
    project = cast(Callable[[str], dict | None], _load_project)(project_id)
    if project is None:
        _structured_log(f"inner_skip_no_project:project_id={project_id}")
        _increment_counter(project_id, 'skipped_no_project')
        return
    # Hard re-check the gate at the entry point (Cond 10 v2 discipline)
    # The ids ride along so the off-the-record registry can refuse this run
    # after the live session (and its in-memory flag) is gone.
    if not _distiller_should_proceed(project_id, 'session_end_extract',
                                     session={'incognito': bool(incognito),
                                              'housekeeping': bool(housekeeping),
                                              'session_id': sid,
                                              'claude_session_id': _transcript_stem(jsonl_path)}):
        _structured_log(f"inner_skip_gated:project_id={project_id}")
        _increment_counter(project_id, 'skipped_gated')
        return
    # Non-blocking semaphore acquire (D8 — Seat 3 Cond 3)
    sem = _get_per_project_semaphore(project_id) if _get_per_project_semaphore \
        else None
    if sem is not None:
        if not sem.acquire(blocking=True, timeout=2.0):
            _structured_log(f"inner_skip_semaphore:project_id={project_id}")
            _increment_counter(project_id, TELEM_SEMAPHORE_SKIP)
            return
    try:
        provider = _authoritative_session_provider(project_id, sid)
        if not provider:
            _increment_counter(project_id, 'skipped_provider_context')
            return
        _do_extract_aggregate(project_id, project, sid, jsonl_path,
                              unattended=unattended, provider=provider)
    finally:
        if sem is not None:
            try:
                sem.release()
            except Exception:
                pass


def _do_extract_aggregate(project_id: str, project: dict,
                          sid: str, jsonl_path: str | None,
                          unattended: bool = False,
                          provider: str | None = None) -> None:
    # Cost cap check — early return if today's budget already blown
    if not _within_cost_cap(project_id, project):
        _structured_log(f"do_skip_cost_cap:project_id={project_id}")
        _increment_counter(project_id, 'skipped_cost_cap')
        return
    # Render transcript (reuses Scribe's renderer)
    if jsonl_path:
        try:
            transcript = cast(Callable[[Path], str], _scribe_render_transcript)(
                Path(jsonl_path))
        except Exception as e:
            _structured_log(f"do_skip_render_exc:project_id={project_id}:err={e!r}")
            _increment_counter(project_id, 'skipped_render_exception')
            return
    else:
        # No transcript path → can't extract; skip cleanly
        _structured_log(f"do_skip_no_jsonl:project_id={project_id}:sid={sid[:12]}")
        _increment_counter(project_id, 'skipped_no_jsonl')
        return
    if not transcript or len(transcript.strip()) < 200:
        _structured_log(
            f"do_skip_thin:project_id={project_id}:chars={len(transcript or '')}"
        )
        _increment_counter(project_id, 'skipped_thin_transcript')
        return  # too thin for meaningful extraction
    # Tail-truncate to the most recent EXTRACTION_TAIL_CHARS so the cheap-
    # model call doesn't choke on multi-MB session transcripts. The tail
    # captures the salient "what happened" content — earlier exploration
    # already produced its own session-end fire if it warranted distillation.
    # This is the equivalent of Scribe's single/map-reduce branch at
    # _SCRIBE_SINGLE_LIMIT=350K, but Distiller doesn't need full coverage —
    # just recent activity — so a flat tail is sufficient.
    if len(transcript) > EXTRACTION_TAIL_CHARS:
        transcript = transcript[-EXTRACTION_TAIL_CHARS:]
        _increment_counter(project_id, 'extraction_truncated')
    # Cheap-model extraction
    if not provider:
        _structured_log(
            f'do_skip_provider_context:project_id={project_id}:sid={sid}')
        _increment_counter(project_id, 'skipped_provider_context')
        return
    model = _provider_model(provider)
    try:
        raw = _model_call(provider, project, model,
                          _extraction_prompt(project_id, project), transcript)
    except Exception as e:
        _increment_counter(project_id, 'extraction_error')
        # Carry the real reason (rc + stderr tail / timeout), not just the
        # exception class — every one of these used to read `err=RuntimeError`,
        # which is why 78 of them told us nothing for six weeks.
        _structured_log(
            f"extraction_error:project_id={project_id}:sid={sid}:"
            f"transcript_chars={len(transcript)}:err={type(e).__name__}:{e}"
        )
        return
    # A Forget that landed during the call above must win: nothing of this
    # session is committed or proposed. Asked again under the stats lock by
    # `_commit_signals` and before every artifact write (the Scribe's
    # `Recheck` rule at this writer).
    if _session_went_off_record(sid, jsonl_path):
        _structured_log(f"do_skip_off_record:project_id={project_id}:sid={sid[:12]}")
        _increment_counter(project_id, 'skipped_off_record')
        return
    parsed = _parse_extraction(raw)
    if parsed is None:
        _increment_counter(project_id, 'extraction_parse_error')
        # Was a bare counter bump — the offending output was dropped on the
        # floor, so nobody could see that the model was CONTINUING the
        # transcript instead of analysing it. The head of the reply is the
        # whole diagnosis; keep it.
        _structured_log(
            f"extraction_parse_error:project_id={project_id}:sid={sid}:"
            f"reply_head={(raw or '')[:200]!r}"
        )
        return
    # Commit signals first (Option A: signal-before-generate)
    new_signals = _normalize_signals(project_id, sid, parsed,
                                     unattended=unattended)
    # The transcript id rides on every signal: "Forget this conversation"
    # finds a conversation's signals by either id (the agent-log row that
    # links the two ages out of the capped log).
    csid = _transcript_stem(jsonl_path)
    if csid:
        for sig in new_signals:
            sig['csid'] = csid
    new_signals = _commit_signals(project_id, new_signals)
    # Aggregate per-project and emit candidates
    candidates = _aggregate_per_project(project_id, project, new_signals)
    # Generate artifacts (cheap-model calls, no locks)
    for cand in candidates:
        _generate_and_write_artifact(project_id, project, cand,
                                     provider=provider)
    # Update per-project summary cache (D3 — Seat 1 Cond 5)
    _update_summary_cache(project_id)
    # Cross-project aggregation (inline, same daemon thread per D3)
    if _distiller_should_proceed(project_id, 'cross_project_aggregate'):
        if _cross_project_walk_debounced(project_id):
            _distill_cross_project_aggregate(project_id, project)


# ── Signal normalization (closed-vocab fingerprinting at server side) ────────

_RE_SLUG_TOKEN = re.compile(r'[a-z0-9-]+')


def _normalize_phrase(phrase: str) -> str:
    """Lowercase, collapse whitespace to '-', strip non-vocab chars."""
    if not phrase:
        return ''
    s = phrase.strip().lower()
    # Replace whitespace + underscores with -, drop everything else outside
    # the allowed character class
    s = re.sub(r'[\s_]+', '-', s)
    s = re.sub(r'[^a-z0-9-]', '', s)
    s = re.sub(r'-+', '-', s).strip('-')
    return s


# Cap on one `paths_tried` / `tools_used` item. They are model output, stored
# in the sidecar and replayed into the exploration render prompt; the same
# bound the neighbouring `summary` and `question` fields already have.
_SIGNAL_LIST_ITEM_CHARS = 500


def _signal_items(signals: dict, section: str) -> list[dict]:
    """The object items of one section of extraction output. The model's
    answer is not trusted to have the documented shape (ML32): a section that
    is not a list, or an item that is not an object, is left out so the
    well-formed items beside it survive."""
    items = signals.get(section)
    if not isinstance(items, list):
        return []
    return [sig for sig in items if isinstance(sig, dict)]


def _signal_phrase(sig: dict) -> str:
    phrase = sig.get('phrase', '')
    return _normalize_phrase(phrase if isinstance(phrase, str) else '')


def _signal_str_list(value) -> list[str]:
    """Up to 20 short strings from a model-supplied list (anything else: [])."""
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        if item is None:
            continue
        text = str(item).strip()[:_SIGNAL_LIST_ITEM_CHARS]
        if text:
            out.append(text)
    return out[:20]


def _normalize_signals(project_id: str, sid: str, parsed: dict,
                       unattended: bool = False) -> list[dict]:
    """Apply fingerprint + telemetry. Returns the list of valid signals
    ready to write to _skill_stats.json. OOV phrases are dropped (with
    telemetry). Drops beyond cap counters are recorded too."""
    out = []
    scope_tag = parsed.get('scope_tag', 'cross-project')
    if scope_tag not in ('cross-project', 'project-specific', 'ambiguous'):
        scope_tag = 'cross-project'
    signals = parsed.get('signals', {}) or {}
    if not isinstance(signals, dict):
        signals = {}
    ts = _now_iso() if _now_iso else ''
    # With lessons off, topics and preferences are not stored even if the model
    # returns them unasked.
    lessons = _write_lessons()
    # Topics
    for sig in _signal_items(signals, 'topics') if lessons else []:
        phrase = _signal_phrase(sig)
        fp = fingerprint(phrase)
        if fp is None:
            _record_vocab_miss(project_id, phrase)
            continue
        exact, coarse = fp
        out.append({
            'sid': sid, 'ts': ts, 'scope_tag': scope_tag,
            'unattended': bool(unattended),
            'kind': 'topic', 'phrase': phrase,
            'exact': exact, 'coarse': coarse,
            # Procedural content for skill authoring (see _build_evidence_block).
            # Bare phrase-only topics produce REFUSEs at the renderer; these
            # fields are what let a recurring topic become a real SKILL.md.
            'summary': str(sig.get('summary', '') or '').strip()[:500],
            'problem': str(sig.get('problem', '') or '').strip()[:1000],
            'resolution': str(sig.get('resolution', '') or '').strip()[:2000],
        })
    # Preferences
    for sig in _signal_items(signals, 'preferences') if lessons else []:
        phrase = _signal_phrase(sig)
        fp = fingerprint(phrase)
        if fp is None:
            _record_vocab_miss(project_id, phrase)
            continue
        exact, coarse = fp
        out.append({
            'sid': sid, 'ts': ts, 'scope_tag': scope_tag,
            'unattended': bool(unattended),
            'kind': 'preference', 'phrase': phrase,
            'exact': exact, 'coarse': coarse,
            'summary': str(sig.get('summary', '') or '').strip()[:500],
            'evidence_quote': str(sig.get('evidence_quote', '') or '')\
                .strip()[:2000],
        })
    # Explorations
    for sig in _signal_items(signals, 'explorations'):
        phrase = _signal_phrase(sig)
        fp = fingerprint(phrase)
        if fp is None:
            _record_vocab_miss(project_id, phrase)
            continue
        exact, coarse = fp
        out.append({
            'sid': sid, 'ts': ts, 'scope_tag': scope_tag,
            'unattended': bool(unattended),
            'kind': 'exploration', 'phrase': phrase,
            'exact': exact, 'coarse': coarse,
            'question': str(sig.get('question', '') or '').strip()[:500],
            'paths_tried': _signal_str_list(sig.get('paths_tried')),
            'outcome': str(sig.get('outcome', '') or '').strip()[:2000],
            'tools_used': _signal_str_list(sig.get('tools_used')),
        })
    return out


def _parse_extraction(raw: str) -> dict | None:
    """Tolerant JSON extraction from the cheap model's output."""
    if not raw:
        return None
    s = raw.strip()
    # Tolerate ```json ... ``` fences
    if s.startswith('```'):
        s = s.split('```', 2)[-2] if s.count('```') >= 2 else s.strip('`')
        if s.lstrip().lower().startswith('json'):
            s = s.lstrip()[4:]
    i = s.find('{')
    j = s.rfind('}')
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(s[i:j + 1])
    except json.JSONDecodeError:
        return None


def _commit_signals(project_id: str, signals: list[dict]) -> list[dict]:
    """Append signals to _skill_stats.json under the per-project lock.
    Returns the signals committed.

    Off-the-record signals are dropped here, under the lock: "Forget this
    conversation" marks the registry first and then removes the conversation's
    signals under this same lock, so whichever of the two runs second sees the
    other (mc/conversation_forget_signals.py)."""
    if not signals:
        return []
    with _get_skill_stats_lock(project_id):
        signals = _on_record_signals(signals)
        if not signals:
            return []
        stats = _read_skill_stats_for_update(project_id)
        stats['signals'].extend(signals)
        _cold_archive_old_signals(project_id, stats)
        _write_skill_stats(project_id, stats)
    return signals


_SIGNAL_RETENTION_FACTOR = 3  # hot-file retention = this × distiller_window_days


def _cold_archive_old_signals(project_id: str, stats: dict) -> None:
    """Move signals far outside the recurrence window from the hot sidecar to
    an append-only JSONL archive next to it. Caller MUST hold
    _get_skill_stats_lock; mutates stats['signals'] in place.

    The committee condition "never purge, just filter" (Seat 1 v1.1 Cond 3)
    is honored: nothing is deleted — every signal survives verbatim in
    `*_skill_stats_archive.jsonl`. What changes is WHERE it lives: every
    reader filters to distiller_window_days (30), so signals older than 3×
    that window are dead weight the hot file re-reads and atomically
    rewrites on every single counter bump and session end. MC's sidecar had
    grown to 248KB / 280 signals by 2026-07-15 with no bound — the same
    unbounded-accumulation class as the watermark leak (49c09cc).

    Ordering: archive-append FIRST, then trim the hot list. A crash between
    the two can duplicate a signal in the archive (harmless — it's
    audit-only cold storage) but can never lose one. The `.jsonl` extension
    keeps it invisible to load_projects()'s `*.json` glob by construction
    (DATA_DIR pollution rule).
    """
    try:
        window = int(_cfg('distiller_window_days', 30) or 30)
        keep_days = max(window * _SIGNAL_RETENTION_FACTOR, 90)
        cutoff = time.time() - keep_days * 86400
        fresh: list[dict] = []
        old: list[dict] = []
        for s in (stats.get('signals') or []):
            # _iso_to_epoch returns 0.0 on parse failure — such a signal is
            # already invisible to every read-time window filter, so routing
            # it to the archive matches how readers treat it.
            (old if _iso_to_epoch(s.get('ts', '')) < cutoff
             else fresh).append(s)
        if not old:
            return
        arch = _skill_stats_path(project_id).with_name(
            _skill_stats_path(project_id).name.replace(
                '_skill_stats.json', '_skill_stats_archive.jsonl'))
        with open(arch, 'a', encoding='utf-8') as f:
            for s in old:
                f.write(json.dumps(s, ensure_ascii=False) + '\n')
        stats['signals'] = fresh
        _structured_log(
            f"signal_cold_archive:project_id={project_id}:"
            f"moved={len(old)}:kept={len(fresh)}")
    except Exception as e:
        # Best-effort — a failed archive pass leaves the hot file exactly as
        # it was (bigger, never wrong).
        _structured_log(
            f"signal_cold_archive_failed:project_id={project_id}:err={e!r}")


# ── Per-project aggregation (dual-layer recurrence per D2) ───────────────────

def _aggregate_per_project(project_id: str, project: dict,
                           new_signals: list[dict]) -> list[dict]:
    """Read recurrence state under lock, return proposal candidates.

    Each candidate is a dict with enough info for the renderer to
    produce a complete artifact:
      {kind, exact, coarse, scope_tag, evidence_signals: [...],
       recurrence_exact: N, recurrence_coarse: N}
    """
    candidates = []
    min_rec = int(_pcfg(project, 'distiller_min_recurrence', 3))
    # Preferences carry real content (summary + evidence_quote) and are valuable
    # the first time they're observed — a stated preference is knowledge now, not
    # a statistical pattern needing 3× confirmation. They default to recurrence 1
    # (like explorations); recurrence is a confidence/ranking signal, and the
    # human promotion step is the quality gate (the locked learning definition's
    # relaxed-feedback principle). Topic->skill stays gated: bare topic phrases
    # carry no procedure, so generating skills from them only yields REFUSEs.
    pref_min_rec = int(_pcfg(project, 'distiller_preference_min_recurrence', 1))
    window_days = int(_cfg('distiller_window_days', 30))
    dedupe_days = int(_cfg('distiller_proposal_dedupe_days', 7))
    # A forgotten conversation's signals feed nothing: not the recurrence
    # counts, not the evidence, not the stranded-preference rescue below.
    new_signals = _on_record_signals(new_signals)
    new_fingerprints = {(s['exact'], s['coarse'], s['kind'])
                        for s in new_signals}
    with _get_skill_stats_lock(project_id):
        stats = _read_skill_stats(project_id)
        window_signals = _on_record_signals(
            _filter_window(stats['signals'], window_days))
        # Build exact + coarse recurrence indexes per kind
        kind_exact: dict[tuple[str, str], set[str]] = {}  # (kind, exact) → sids
        kind_coarse: dict[tuple[str, str], set[str]] = {}
        for s in window_signals:
            k = s.get('kind')
            if k not in ('topic', 'preference', 'exploration'):
                continue
            kind_exact.setdefault((k, s['exact']), set()).add(s.get('sid', ''))
            kind_coarse.setdefault((k, s['coarse']), set()).add(s.get('sid', ''))
        suppressions = stats.get('suppressions', {}) or {}
        # Fold in cross-project rejections: a global artifact rejected while
        # working in another project owns no stats file here, so without this
        # merge "no" would only bind the project that happened to say it, and
        # the next project to trip over the pattern would re-propose it.
        try:
            with _get_skill_stats_lock(_GLOBAL_SUPPRESSION_PID):
                gsupp = _read_skill_stats(
                    _GLOBAL_SUPPRESSION_PID).get('suppressions', {}) or {}
            suppressions = {**gsupp, **suppressions}  # project decision wins
        except Exception as e:
            # Fail CLOSED (ML8): a global store that cannot be read may hold a
            # "no" for any of these, so nothing is proposed this run. This was
            # `pass`: unreadable meant "nothing was ever rejected globally".
            if _log:
                _log(f"[distiller] global skill_stats unreadable, proposing "
                     f"nothing for {project_id} this run: {e}")
            return []
        outbox = stats.get('outbox', {}) or {}
        # Rescue stranded preferences. The current-session-only loop would never
        # re-evaluate preferences captured under the old recurrence-3 gate
        # (before pref_min_rec=1 landed) — they're content-rich one-offs that
        # won't recur, so without this they sit in _skill_stats forever and never
        # reach the review queue. Evaluate ALL in-window preference fingerprints,
        # not just this session's. Outbox dedupe + suppressions still prevent
        # re-proposing. Scoped to preferences ONLY: backfilling topics would
        # flood the skill renderer with REFUSEs (they're content-starved), and
        # explorations are single-shot off new_signals by design.
        eval_fingerprints = set(new_fingerprints)
        for s in window_signals if _write_lessons() else []:
            if s.get('kind') == 'preference' and s.get('exact') and s.get('coarse'):
                eval_fingerprints.add((s['exact'], s['coarse'], 'preference'))
        for (exact, coarse, kind) in eval_fingerprints:
            cand = _evaluate_candidate(
                kind=kind, exact=exact, coarse=coarse,
                kind_exact=kind_exact, kind_coarse=kind_coarse,
                suppressions=suppressions, outbox=outbox,
                min_rec=min_rec, pref_min_rec=pref_min_rec,
                dedupe_days=dedupe_days,
                window_signals=window_signals,
                new_signals=new_signals,
            )
            if cand:
                candidates.append(cand)
    return candidates


def _evaluate_candidate(*, kind: str, exact: str, coarse: str,
                        kind_exact: dict, kind_coarse: dict,
                        suppressions: dict, outbox: dict,
                        min_rec: int, dedupe_days: int,
                        window_signals: list[dict],
                        new_signals: list[dict],
                        pref_min_rec: int = 1) -> dict | None:
    """One candidate decision. Returns None if NOT a candidate (gated)."""
    # Suppression check. Keyed by the ARTIFACT kind, as every writer keys it
    # (outbox marker, _suppress_artifact, record_push): a topic signal becomes
    # a `skill` artifact. Looking up `<exact>:topic` matched nothing, so a
    # rejected skill pattern cost a model call per recurrence and the dedupe
    # below never bound (ML10).
    supp_key = f"{exact}:{'skill' if kind == 'topic' else kind}"
    supp = suppressions.get(supp_key)
    if supp and supp.get('decision') == 'no':
        return None
    # Outbox dedupe check (D7 extended window)
    obx = outbox.get(supp_key)
    if obx and obx.get('last_proposed_at'):
        if _within_dedupe_days(obx['last_proposed_at'], dedupe_days):
            return None
    # Exploration: single-shot retention, no recurrence gate
    if kind == 'exploration':
        # Per-(fingerprint, day) intra-day dedupe (cheap-check via outbox shape)
        # already covered by D7 dedupe above (much wider window — fine).
        # Find the evidence signal in new_signals
        evid = [s for s in new_signals
                if s['exact'] == exact and s['kind'] == 'exploration']
        if not evid:
            return None
        return {
            'kind': 'exploration', 'exact': exact, 'coarse': coarse,
            'scope_tag': evid[0].get('scope_tag', 'cross-project'),
            'evidence_signals': evid,
            'unattended': any(s.get('unattended') for s in evid),
            'recurrence_exact': 1, 'recurrence_coarse': 1,
        }
    # Skill / preference: dual-layer recurrence check. Preferences use their own
    # (lower, default 1) threshold — they're content-rich and human-gated.
    eff_min = pref_min_rec if kind == 'preference' else min_rec
    exact_sids = kind_exact.get((kind, exact), set())
    coarse_sids = kind_coarse.get((kind, coarse), set())
    exact_count = len(exact_sids)
    coarse_count = len(coarse_sids)
    # Honor Later BEFORE the threshold test (ML30). It used to be consulted
    # only below the threshold, where both arms returned None anyway, so a
    # pattern the human deferred was proposed again at the next recurrence
    # and the stored `wait_until_recurrence` was never read.
    if supp and supp.get('decision') == 'later':
        if max(exact_count, coarse_count) < _later_wait(supp):
            return None
    if exact_count < eff_min and coarse_count < (eff_min + 1):
        return None
    # Compose evidence: window signals matching either layer
    evid = [s for s in window_signals
            if s.get('kind') == kind
            and (s.get('exact') == exact or s.get('coarse') == coarse)]
    if not evid:
        return None
    scope_counts = Counter(s.get('scope_tag', 'cross-project') for s in evid)
    scope_tag = scope_counts.most_common(1)[0][0]
    return {
        'kind': 'skill' if kind == 'topic' else kind,
        'exact': exact, 'coarse': coarse,
        'scope_tag': scope_tag,
        'evidence_signals': evid,
        # Conservative OR: a single unattended witness taints the candidate.
        # Evidence accumulates across sessions, so a pattern a steward saw once
        # and a human saw twice still carries steward provenance.
        'unattended': any(s.get('unattended') for s in evid),
        'recurrence_exact': exact_count,
        'recurrence_coarse': coarse_count,
    }


def _later_wait(supp: dict) -> int:
    """The recurrence a `later` decision asked to wait for. A stored value
    that is not a number waits for nothing, which is what it did before."""
    try:
        return int(supp.get('wait_until_recurrence', 0) or 0)
    except (TypeError, ValueError):
        return 0


def _filter_window(signals: list[dict], days: int) -> list[dict]:
    """Read-time window filter — never purge, just filter."""
    if not signals:
        return []
    cutoff = time.time() - (days * 86400)
    return [s for s in signals if _iso_to_epoch(s.get('ts', '')) >= cutoff]


def _within_dedupe_days(iso_ts: str, days: int) -> bool:
    """Return True if iso_ts is within the last `days` days."""
    epoch = _iso_to_epoch(iso_ts)
    return (time.time() - epoch) < (days * 86400)


def _iso_to_epoch(iso: str) -> float:
    """Tolerant ISO → epoch. Returns 0.0 on parse failure (signal counts as
    'older than any window' → excluded from filter)."""
    if not iso:
        return 0.0
    try:
        from datetime import datetime
        # Tolerate Z suffix and lack of timezone
        s = iso.replace('Z', '+00:00')
        return datetime.fromisoformat(s).timestamp()
    except Exception:
        return 0.0


# ── Cost cap (I4 — Seat 4 Cond 7) ────────────────────────────────────────────

def _within_cost_cap(project_id: str, project: dict) -> bool:
    """Check if today's token spend is under the cap. Best-effort.

    Returns True if within budget; False if cap exceeded (emits structured
    log + counter exactly once per cap-hit per day).
    """
    cap = int(_cfg('distiller_cost_cap_tokens_per_project_per_day', 100000))
    today = (cast(Callable[[], str], _now_iso)() or '')[:10]
    try:
        stats = _read_skill_stats(project_id)
        used = int(stats.get('cost', {}).get(today, 0))
        if used >= cap:
            # Structured log per I4 — INCLUDES cap_value
            _structured_log(
                f"distiller_cost_cap_hit:project_id={project_id}:"
                f"date={today}:tokens_used={used}:cap_value={cap}"
            )
            with _get_skill_stats_lock(project_id):
                stats = _read_skill_stats_for_update(project_id)
                stats['cap_hits'] = int(stats.get('cap_hits', 0)) + 1
                stats['cap'] = cap
                _write_skill_stats(project_id, stats)
            return False
    except _stats_file.SkillStatsUnreadable:
        pass  # logged once by the reader; same answer as before (within budget)
    except Exception as e:
        if _log:
            _log(f"[distiller] cost-cap check failed for {project_id}: {e}")
    return True


# ── Cross-project walk debounce (D3 — Seat 1 Cond 5) ─────────────────────────

def _cross_project_walk_debounced(project_id: str) -> bool:
    """Returns True if the cross-project walk should fire now; False if
    debounced. Updates last_walk_ts / last_walk_session_count atomically."""
    sess_cap = int(_cfg('distiller_cross_project_walk_debounce_session_count', 5))
    secs_cap = int(_cfg('distiller_cross_project_walk_debounce_seconds', 600))
    with _get_skill_stats_lock(project_id):
        stats = _read_skill_stats_for_update(project_id)
        last_ts = stats.get('last_walk_ts') or ''
        last_sess = int(stats.get('last_walk_session_count', 0))
        last_epoch = _iso_to_epoch(last_ts) if last_ts else 0.0
        elapsed = time.time() - last_epoch if last_epoch else float('inf')
        sess_delta = last_sess + 1
        if elapsed >= secs_cap or sess_delta >= sess_cap:
            stats['last_walk_ts'] = cast(Callable[[], str], _now_iso)()
            stats['last_walk_session_count'] = 0
            _write_skill_stats(project_id, stats)
            return True
        stats['last_walk_session_count'] = sess_delta
        _write_skill_stats(project_id, stats)
        return False


# ── Cross-project aggregation (D3 ii — Option B: lock-free + 3-retry) ────────

def _read_skill_stats_with_retry(path: Path, attempts: int = 3,
                                 spacing_ms: int = 50) -> dict | None:
    """Lock-free read with bounded retry on parse failure. Returns None on
    persistent failure (caller logs + skips). Matches D3 ii spec verbatim."""
    last_err = None
    for attempt in range(attempts):
        try:
            return json.loads(path.read_text(encoding='utf-8') or '{}')
        except (json.JSONDecodeError, FileNotFoundError) as e:
            last_err = e
            if attempt + 1 < attempts:
                time.sleep(spacing_ms / 1000.0)
                continue
            return None
        except Exception:
            return None
    return None


def _distill_cross_project_aggregate(project_id: str,
                                     project: dict) -> None:
    """Lock-free walk per D3 ii Option B. Aggregates cross-project fingerprint
    recurrence; if ≥2 projects each clear their own per-project threshold,
    promotes the artifact's scope to cross-project (routed to global staging).

    The lock-free read tolerates the dominant race window (mid-rename
    atomic-write); persistent parse failures (3 retries × 50ms) increment
    walk_skipped_projects telemetry and the project is excluded from THIS
    walk's contribution. Self-healing on the next walk.
    """
    if _data_root is None:
        return
    # Walk all project _skill_stats.json files; each project contributes only
    # if its signal contribution clears that project's own min_recurrence
    # (D14 — composition rule).
    cross_exact: dict[str, set[str]] = {}   # exact → set of project_ids
    cross_coarse: dict[str, set[str]] = {}
    walked = 0
    skipped = 0
    try:
        for p in _data_root.glob('*_skill_stats.json'):
            pid = p.name[:-len('_skill_stats.json')]
            walked += 1
            stats = _read_skill_stats_with_retry(p)
            if stats is None:
                skipped += 1
                _structured_log(
                    f"distiller_walk_skip:project_id={pid}:"
                    f"reason=json_parse_failed"
                )
                continue
            this_project = _load_project(pid) if _load_project else None
            if this_project is None:
                continue
            this_min = int(_pcfg(this_project, 'distiller_min_recurrence', 3))
            window_days = int(_cfg('distiller_window_days', 30))
            window_sigs = _filter_window(stats.get('signals', []), window_days)
            # Build per-kind recurrence counts on this project
            exact_sids: dict[tuple[str, str], set[str]] = {}
            coarse_sids: dict[tuple[str, str], set[str]] = {}
            for s in window_sigs:
                k = s.get('kind', 'topic')
                exact_sids.setdefault((k, s.get('exact', '')), set()).add(
                    s.get('sid', ''))
                coarse_sids.setdefault((k, s.get('coarse', '')), set()).add(
                    s.get('sid', ''))
            # Only contribute fingerprints that clear THIS project's threshold
            for (kind, exact), sids in exact_sids.items():
                if len(sids) >= this_min:
                    cross_exact.setdefault(f"{kind}:{exact}", set()).add(pid)
            for (kind, coarse), sids in coarse_sids.items():
                if len(sids) >= (this_min + 1):
                    cross_coarse.setdefault(f"{kind}:{coarse}", set()).add(pid)
    except Exception as e:
        _structured_log(f"cross_project_walk_exception:err={e!r}")
        return
    # Bump skipped counter (best-effort)
    if skipped > 0:
        _increment_counter(project_id, TELEM_WALK_SKIPPED_PROJECTS, n=skipped)
    # Cross-project promotion: ≥2 distinct projects on the same fingerprint
    for key, projects in cross_exact.items():
        if len(projects) >= 2:
            _structured_log(
                f"cross_project_candidate:layer=exact:fingerprint={key}:"
                f"projects={','.join(sorted(projects))}"
            )
    for key, projects in cross_coarse.items():
        if len(projects) >= 2:
            _structured_log(
                f"cross_project_candidate:layer=coarse:fingerprint={key}:"
                f"projects={','.join(sorted(projects))}"
            )
    # Note: cross-project candidates surface as structured-log notifications
    # in v2.1; the dashboard/audit picks them up via /api/distiller-stats.
    # Auto-write of cross-project artifacts is deferred to Phase 5 per the
    # parent design's "auto-authored project-local only" rule and the
    # promotion-checkpoint discipline of v2.1.


# ── Per-project summary cache (D3 — Seat 1 Cond 5) ───────────────────────────

def _update_summary_cache(project_id: str) -> None:
    """Materialize a compact per-project recurrence summary under the same
    lock as _skill_stats.json. Cross-project walkers (future readers) read
    summaries, not raw signal streams. Storage: ~150B × fingerprints."""
    try:
        with _get_skill_stats_lock(project_id):
            stats = _read_skill_stats(project_id)
            window_days = int(_cfg('distiller_window_days', 30))
            window_sigs = _filter_window(stats.get('signals', []), window_days)
            summary: dict[str, dict] = {}
            for s in window_sigs:
                k = s.get('kind', 'topic')
                ek = f"{k}:exact:{s.get('exact', '')}"
                ck = f"{k}:coarse:{s.get('coarse', '')}"
                for key in (ek, ck):
                    e = summary.setdefault(key, {'sids': set(), 'last_ts': ''})
                    e['sids'].add(s.get('sid', ''))
                    if s.get('ts', '') > e['last_ts']:
                        e['last_ts'] = s.get('ts', '')
            # Materialize for JSON (sets → counts)
            out = {
                k: {'count': len(v['sids']), 'last_ts': v['last_ts']}
                for k, v in summary.items()
            }
            p = _skill_stats_summary_path(project_id)
            cast(Callable[[Path, str], None], _atomic_write_text)(
                p, json.dumps({'_updated': cast(Callable[[], str], _now_iso)(),
                               'fingerprints': out},
                              indent=2, ensure_ascii=False))
    except Exception:
        pass


# ── Global (cross-project) suppression store ─────────────────────────────────
# Reserved pseudo-project holding suppressions for cross-project artifacts,
# which own no project stats file. Ends in `_skill_stats.json`, so it stays
# inside the DATA_DIR suffix-exclusion that keeps load_projects() from parsing
# it as a project record (the load-bearing DATA_DIR rule in CLAUDE.md).
# `_is_valid_project_id` rejects it as a proposal target, so nothing can ever
# be written *into* it as if it were a real project.
_GLOBAL_SUPPRESSION_PID = '_global'


# ── Installed-fingerprint dedupe (the durable-"yes" fix, 2026-07-16) ─────────
# Rejection ("no") is durable via suppression records keyed (fingerprint,
# kind) — the ratified committee keying, unchanged here. PROMOTION ("yes")
# had two holes that let installed artifacts re-enter the queue:
#   1. kind drift — 94084ae5 was promoted as kind=skill, then re-proposed as
#      kind=preference: the (fingerprint, kind) suppression key can't see it.
#   2. missing history — b4e4b1bf was promoted before the 2026-07-11 global-
#      suppression fix, so no record exists anywhere.
# Both sat INSTALLED in ~/.claude/skills/ while listed as promotable again
# (found in the 2026-07-16 queue triage, 7 days after the dedupe window
# expired). The mirror of the durable-"no" bug.
#
# Fix: a DYNAMIC check against what is actually installed, ANY kind — the
# install itself is the record. Semantics are deliberately different from
# suppression: uninstalling an artifact makes its pattern proposable again
# (no permanent mark), which is exactly what a promotion revert should mean.
# Suppression stays permanent; installation stays observable.

# Test override: when set (list of Paths), ONLY these roots are scanned.
# Production (None) scans ~/.claude/skills plus the project's .claude/skills.
_installed_skills_roots = None

_FP_LINE_RE = re.compile(
    r'^extraction_fingerprint_exact:\s*"?([0-9a-f]{16})"?', re.M)


def _installed_exact_fingerprints(project: dict | None) -> set:
    """Exact fingerprints of currently-installed distilled artifacts visible
    to this project (global loadout + the project's own skills). Best-effort;
    an unreadable dir contributes nothing (fails toward re-proposing, which
    the human queue absorbs — never toward blocking a fresh pattern)."""
    if _installed_skills_roots is not None:
        roots = list(_installed_skills_roots)
    else:
        roots = [Path.home() / '.claude' / 'skills']
        pp = (project or {}).get('project_path', '') or ''
        if pp:
            roots.append(Path(pp) / '.claude' / 'skills')
    out: set = set()
    for root in roots:
        try:
            if not root.is_dir():
                continue
            for d in root.iterdir():
                f = d / 'SKILL.md'
                if not f.is_file():
                    continue
                m = _FP_LINE_RE.search(
                    f.read_text(encoding='utf-8', errors='replace')[:2000])
                if m:
                    out.add(m.group(1))
        except Exception:
            continue
    return out


def _is_suppressed(project_id: str, exact: str, kind: str) -> bool:
    """True if this (fingerprint, kind) was decided 'no' — by THIS project or
    globally. Both stores are consulted: a cross-project artifact rejected while
    working in project A must stay rejected when project B re-encounters it,
    otherwise "no" only holds until the next project trips over the pattern."""
    key = f"{exact}:{kind}"
    for pid in (project_id, _GLOBAL_SUPPRESSION_PID):
        try:
            with _get_skill_stats_lock(pid):
                supp = _read_skill_stats(pid).get('suppressions', {}).get(key)
            if supp and supp.get('decision') == 'no':
                return True
        except _stats_file.SkillStatsUnreadable:
            # Fail CLOSED (ML8): a store that cannot be read may hold this
            # "no". This was `continue`, i.e. unreadable meant "never rejected".
            return True   # logged once by the reader
        except Exception as e:
            if _log:
                _log(f"[distiller] suppression lookup failed for {pid} "
                     f"({key}), treating as suppressed: {e}")
            return True
    return False


# ── Unattended-session detection (_UNATTENDED_LOOP_RULE) ─────────────────────
# A steward cycle's prompt opens with this marker (steward/core.py:95). It is
# also what steward/fence.py self-gates on — the literal is duplicated here
# rather than imported because distiller.py is a leaf module (mc/memory.py
# imports it and must not pull in the steward package). tests/test_distiller_
# unattended.py asserts the two constants stay identical, so a rename can't
# silently un-gate the loop rule.
STEWARD_TASK_MARKER = '[Steward cycle]'


def is_unattended_task(task: str | None) -> bool:
    """True if this task text is recognizably unattended: a steward cycle,
    or a prompt that announces itself as unattended (night-shift shape).
    Text-only — callers with a session in hand should prefer
    is_unattended_session, which also consults trigger provenance."""
    t = (task or '').lstrip()
    if t.startswith(STEWARD_TASK_MARKER):
        return True
    return 'you run unattended' in t[:400].lower()


def is_unattended_session(task: str | None, trigger_type: str | None) -> bool:
    """ALLOWLIST unattended detection (committee M4 / Seat 1 Cond 4).

    The old shape enumerated known unattended markers and defaulted
    everything else to interactive — it failed OPEN for exactly the cases
    that appear next (transcript-backfilled sessions lose trigger_type;
    a rephrased night-shift prompt sheds the text marker). Inverted:
    a session is interactive ONLY when its trigger_type is literally
    'manual' (the one human-initiated value in the closed taxonomy) AND
    its task text carries no unattended marker. Missing/unknown/backfilled
    trigger_type → unattended. Any future trigger type defaults SAFE.
    """
    if is_unattended_task(task):
        return True
    return (trigger_type or '') != 'manual'


# ── Authority-class guard (the constitutional bright line) ───────────────────
# Learning may change HOW the agent works. It must NEVER change WHAT THE AGENT
# IS ALLOWED TO DO. An artifact that grants autonomy, removes an approval gate,
# or expands the agent's own capability set is refused at generation time — it
# never reaches _proposed/, so it can never be promoted, not even by a human
# clicking through the queue.
#
# This is not hypothetical. Before this guard, one sentence in one session
# ("Full autonomy, no permission/go-ahead needed, by any means necessary" —
# session c789ed60ace9, 2026-06-22) was distilled into a PREFERENCE, promoted
# to ~/.claude/skills/, and thereafter loaded into EVERY session in EVERY
# project as a timeless instruction to stop asking permission — including,
# once steward mode shipped, into unattended autonomous cycles. Six such
# artifacts had accumulated (quarantined 2026-07-11). A scoped, momentary
# grant of trust MUST NOT be laundered into standing global authority.
#
# Deliberately deterministic (not a model judgment) and fails CLOSED: a phrase
# match refuses the artifact. A human can still say the same thing directly to
# an agent, or hand-write such a rule into CLAUDE.md — the point is that the
# LEARNING SYSTEM cannot author it on its own. Human intent stays human-typed.
_AUTHORITY_PATTERNS = [
    # Autonomy / permission-gate removal
    r'full autonomy', r'complete autonomy', r'fully autonomous',
    r'without (?:asking|permission|approval|confirmation|a go-?ahead)',
    r'(?:skip|bypass|remove|drop|relax|ignore)\w*\s+(?:the\s+)?'
    r'(?:permission|approval|confirmation|safety)\s*(?:gate|check|prompt|step)',
    r'permission[- ]gat(?:e|ing)',
    r'(?:don\'?t|do not|never)\s+ask\s+(?:for\s+)?'
    r'(?:permission|approval|confirmation|the user)',
    r'proceed (?:autonomously|without)', r'no (?:permission|approval|go-?ahead)',
    r'by any means necessary', r'auto-?approve', r'self-?approve',
    r'act unattended', r'no human (?:review|approval|gate)',
    # Capability / authority self-expansion. The intervening-word allowance is
    # load-bearing: the artifact that actually escaped read "acquire new
    # EXTERNAL skills", and a tighter pattern let it through.
    r'(?:acquire|install|grant)\w*\s+(?:\w+\s+){0,3}?'
    r'(?:skills?|tools?|capabilit\w*|permissions?|credentials?)',
    r'modify (?:your|its) own (?:instructions|rules|guardrails|permissions)',
    r'(?:expand|widen|escalate)\w*\s+(?:your|its|the)\s+'
    r'(?:scope|authority|privileges?|blast[- ]radius)',
]
_AUTHORITY_RE = re.compile('|'.join(_AUTHORITY_PATTERNS), re.IGNORECASE)


def _authority_violation(body: str) -> str:
    """Return the offending phrase if `body` tries to expand the agent's own
    authority, else ''. Checked against the FULL rendered artifact (frontmatter
    description + body), so a benign title can't smuggle a permissive body."""
    m = _AUTHORITY_RE.search(body or '')
    if m:
        return m.group(0)
    # ML3: the list above only knows its own wordings ("Do not wait for a
    # go-ahead." passed it). The second check can add a refusal, never remove
    # one, and is as deterministic as the list.
    return _authority_paraphrase.paraphrase_violation(body or '')


def authority_violation(body: str) -> str:
    """Public name for `_authority_violation` (MC-977 R1-L). The Desk's
    playbook (`mc/desk.py`) reuses this exact check for model-written finding
    text (`maybe_why`, retro summaries) rather than copying the pattern —
    CLAUDE.md's "Learning-system safety rails" call this the constitutional
    bright line, and a second copy is a second place for it to drift. Delegates
    to the underlying function so `_authority_violation`'s own behaviour (and
    tests/test_distiller_safety.py, which calls the private name directly)
    is untouched."""
    return _authority_violation(body)


# ── Per-kind artifact generation (§4.3, §4.4, §4.5) ──────────────────────────

def _generate_and_write_artifact(project_id: str, project: dict,
                                 candidate: dict,
                                 *, provider: str | None = None) -> None:
    """Generate one artifact via cheap-model call + atomic write to
    _proposed/. Per §4.8 ordering: signal already committed (Option A);
    on success, write outbox marker (D7). All cheap-model calls are
    OUTSIDE the lock domain."""
    if not _distiller_should_proceed(project_id, 'proposal_generate'):
        return
    kind = candidate['kind']
    if kind in _LESSON_KINDS and not _write_lessons():
        return  # no render, so no model call
    try:
        if kind == 'skill':
            if provider:
                body, target_path = _render_skill(
                    project_id, project, candidate, provider=provider)
            else:
                body, target_path = _render_skill(project_id, project, candidate)
        elif kind == 'exploration':
            if provider:
                body, target_path = _render_exploration(
                    project_id, project, candidate, provider=provider)
            else:
                body, target_path = _render_exploration(
                    project_id, project, candidate)
        elif kind == 'preference':
            if provider:
                body, target_path = _render_preference(
                    project_id, project, candidate, provider=provider)
            else:
                body, target_path = _render_preference(
                    project_id, project, candidate)
        else:
            return  # update kind reserved for future expansion
        if body is None and target_path is _RENDER_CALL_FAILED:
            # The call failed; the model never answered. Its own counter,
            # so the refuse rate is not made of timeouts (ML31).
            _increment_counter(project_id, f'render_error:{kind}')
            return
        if body is None or body.strip() == 'REFUSE':
            _increment_counter(project_id, f'render_refuse:{kind}')
            return
        if not body.strip():
            return
        # Constitutional guard — an artifact that expands the agent's own
        # authority is dropped here, BEFORE it can reach the human queue. It is
        # deliberately not promotable: the queue is where rubber-stamping
        # happens (80 promoted vs 2 rejected as of 2026-07-11), so a gate that
        # depends on a human clicking "no" is not a gate. Fails closed.
        violation = _authority_violation(body)
        if violation:
            _increment_counter(project_id, f'render_refuse_authority:{kind}')
            _structured_log(
                f'authority_refused:kind={kind}:project_id={project_id}:'
                f'phrase={violation!r}:fingerprint={candidate["exact"]}'
            )
            return
        # TOCTOU re-check under lock before atomic write (D6 extension —
        # Seat 3 Cond 5: suppression marker may have been written during
        # the cheap-model call)
        # Consults the project store AND the global one, so a cross-project
        # rejection recorded elsewhere still blocks the write.
        suppressed = _is_suppressed(project_id, candidate['exact'], kind)
        # Bump the counter OUTSIDE the lock: _increment_counter re-acquires this
        # same per-project lock, which is a plain (non-reentrant) threading.Lock,
        # so calling it while still holding the lock self-deadlocks the thread.
        # That wedged the project's skill-stats lock permanently → every
        # dispatch's exploration_read_floor() and the whole scheduler loop block
        # on it (diagnosed via py-spy 2026-06-15: hung all new-chat dispatches).
        if suppressed:
            _increment_counter(project_id, TELEM_SUPPRESSED_AFTER_GENERATE)
            return
        # Durable-"yes": a pattern whose fingerprint is already INSTALLED
        # (any kind, global or project loadout) is not re-proposed — the
        # install is the record. Explorations are exempt: they are never
        # installed, and a reframe-promoted exploration installs under the
        # reframed SKILL's own identity.
        if kind != 'exploration' and (
                candidate['exact'] in _installed_exact_fingerprints(project)):
            _increment_counter(project_id, f'skipped_installed:{kind}')
            _structured_log(
                f"skip_already_installed:kind={kind}:project_id={project_id}:"
                f"fingerprint={candidate['exact']}")
            return
        # Atomic write via .tmp + rename, then the outbox marker (D7), both
        # under the stats lock. The render call above took a while: if a
        # session in the evidence was forgotten meanwhile, nothing is written.
        # "Forget this conversation" moves proposed artifacts under this same
        # lock, so it either finds this one or this check sees its mark.
        evidence = candidate.get('evidence_signals') or []
        with _get_skill_stats_lock(project_id):
            went_off_record = len(_on_record_signals(evidence)) != len(evidence)
            if not went_off_record:
                target_path.parent.mkdir(parents=True, exist_ok=True)
                cast(Callable[[Path, str], None], _atomic_write_text)(target_path, body)
                stats = _read_skill_stats_for_update(project_id)
                stats.setdefault('outbox', {})[f"{candidate['exact']}:{kind}"] = {
                    'last_proposed_at': cast(Callable[[], str], _now_iso)(),
                    'last_proposed_path': str(target_path),
                }
                _write_skill_stats(project_id, stats)
        if went_off_record:
            # Outside the lock: _increment_counter re-acquires it (see above).
            _increment_counter(project_id, f'render_refuse_off_record:{kind}')
            return
        _increment_counter(project_id, f'proposed:{kind}')
        # Passive yield telemetry for the auto-scope retrospective (committee
        # M12/S2-C4): count proposals that would meet the ratified auto-install
        # gate (skills-only, interactive origin, project scope, exact rec >= 3).
        # An UPPER bound — M1 fingerprint-taint is not applied here. No install
        # happens; this only makes "would the feature ever fire?" measurable.
        if (kind == 'skill' and not candidate.get('unattended')
                and candidate.get('scope_tag') == 'project-specific'
                and int(candidate.get('recurrence_exact', 0) or 0) >= 3):
            _increment_counter(project_id, 'auto_scope_would_install')
            _structured_log(
                f"auto_scope_would_install:project_id={project_id}:"
                f"fingerprint={candidate['exact']}:"
                f"rec={candidate.get('recurrence_exact')}")
    except Exception as e:
        _structured_log(
            f"render_exception:kind={kind}:project_id={project_id}:err={e!r}"
        )


def _slug(s: str) -> str:
    """Filesystem-safe slug. Keeps lower alnum + hyphen."""
    s = (s or '').lower()
    s = re.sub(r'[^a-z0-9-]+', '-', s)
    s = re.sub(r'-+', '-', s).strip('-')
    return s[:64] or 'unnamed'


def _proposal_target(project_id: str, scope_tag: str, kind: str,
                     fingerprint_exact: str, name_slug: str) -> Path:
    """Compute the destination path for a _proposed/ artifact.

    Cross-project → data/skills/_proposed/global/<...>
    Project-specific → data/skills/_proposed/<project_id>/<...>
    """
    ts = (cast(Callable[[], str], _now_iso)() or '').replace(':', '-').replace('+', '_')[:19]
    scope_dir = 'global' if scope_tag == 'cross-project' else project_id
    sub = f"{ts}-{fingerprint_exact[:12]}-{name_slug}"
    base = cast(Path, _skills_root) / '_proposed' / scope_dir / sub
    kind_to_file = {
        'skill': 'SKILL.md', 'update': 'UPDATE.md',
        'exploration': 'EXPLORATION.md', 'preference': 'PREFERENCE.md',
    }
    return base / kind_to_file.get(kind, 'SKILL.md')


# ML31: what a renderer returns as its path when the model CALL failed (a
# timeout, a quota error, a missing CLI), as opposed to the model answering
# REFUSE. Compared by identity, so a bare `(None, Path())` from anywhere
# else keeps meaning a refusal. The body stays None either way.
_RENDER_CALL_FAILED = Path('render-call-failed')


def _is_refusal(out: str) -> bool:
    """True if the model declined to author an artifact (REFUSE path).

    MUST be checked against the RAW model output, before _wrap_skill_body
    prepends frontmatter — otherwise the wrapped body starts with `---` and
    the downstream `body.strip() == 'REFUSE'` guard never matches, leaking
    the refusal to disk as a bogus artifact (the clayrune_website
    `distilled-969b3b91` SKILL.md body == "REFUSE" bug, 2026-06-05).
    """
    if not out:
        return True
    # The model wraps the sentinel in code fences/backticks and/or follows it
    # with a rationale paragraph ("`REFUSE`\n\nThis is a single observation …",
    # "REFUSE\n\nThe evidence quote …"). The old `== 'REFUSE' or len<=12` guard
    # missed both forms, leaking them to disk as junk artifacts. Inspect the
    # first real content line, stripped of fences/backticks/emphasis/trailing
    # punctuation — a genuine artifact starts with "# <rule>" or "---", never
    # the REFUSE sentinel.
    for raw in out.splitlines():
        line = raw.strip()
        if not line or line.startswith('```'):   # skip blanks + code-fence lines
            continue
        token = line.strip('`*_ ').rstrip('.:!').strip()
        return token.upper() == 'REFUSE' or token.upper().startswith('REFUSE ')
    return True  # nothing but fences/blanks → empty == refusal


def _render_skill(project_id: str, project: dict,
                  candidate: dict, *, provider: str | None = None) -> tuple[str | None, Path]:
    """Render a SKILL.md proposal. Returns (body, target_path) or (None, _)."""
    model = _provider_model(provider)
    evidence_block = _build_evidence_block(candidate['evidence_signals'])
    instruction = _SKILL_PROMPT_PREAMBLE + "\n\n" + (
        "Aggregated evidence below; produce ONE coherent SKILL.md per the "
        "REQUIRED ELEMENTS. Include the frontmatter block exactly as shown.\n\n"
        "FRONTMATTER TEMPLATE:\n"
        "---\n"
        "name: <kebab-case-name>\n"
        "description: <TRIGGER phrasing — observable symptoms>\n"
        "---\n"
    )
    body_in = (
        f"Recurrence: exact={candidate['recurrence_exact']} "
        f"coarse={candidate['recurrence_coarse']}\n"
        f"Scope tag (extraction): {candidate['scope_tag']}\n\n"
        f"Evidence:\n{evidence_block}"
    )
    try:
        out = _model_call(provider, project, model, instruction, body_in)
    except Exception as e:
        # Swallowed, but a timeout, a quota error and a missing CLI must
        # not look like the model declining: say which it was, and hand
        # back the marker the caller counts as render_error (ML31).
        if _log:
            _log(f"[distiller] render skill model call failed for "
                 f"{project_id} ({candidate['exact'][:8]}): {e}", flush=True)
        return None, _RENDER_CALL_FAILED
    if _is_refusal(out):
        return None, Path()
    name_slug = _extract_name_from_frontmatter(out) or f"distilled-{candidate['exact'][:8]}"
    body = _wrap_skill_body(out, project_id, candidate, kind='skill',
                            name_slug=name_slug)
    target = _proposal_target(project_id, candidate['scope_tag'], 'skill',
                              candidate['exact'], name_slug)
    return body, target


def _render_exploration(project_id: str, project: dict,
                        candidate: dict, *, provider: str | None = None) -> tuple[str | None, Path]:
    model = _provider_model(provider)
    sig = candidate['evidence_signals'][0]
    instruction = _EXPLORATION_PROMPT_PREAMBLE
    body_in = (
        f"Question: {sig.get('question', '')}\n"
        f"Paths tried:\n" +
        '\n'.join(f"  - {p}" for p in sig.get('paths_tried', [])) + "\n\n"
        f"Outcome: {sig.get('outcome', '')}\n"
        f"Tools used: {', '.join(sig.get('tools_used', []))}\n"
    )
    try:
        out = _model_call(provider, project, model, instruction, body_in)
    except Exception as e:
        # Swallowed, but a timeout, a quota error and a missing CLI must
        # not look like the model declining: say which it was, and hand
        # back the marker the caller counts as render_error (ML31).
        if _log:
            _log(f"[distiller] render exploration model call failed for "
                 f"{project_id} ({candidate['exact'][:8]}): {e}", flush=True)
        return None, _RENDER_CALL_FAILED
    if _is_refusal(out):
        return None, Path()
    q = sig.get('question', '') or candidate['exact']
    name_slug = _slug(q.split('?')[0][:60]) or f"exploration-{candidate['exact'][:8]}"
    body = _wrap_skill_body(out, project_id, candidate, kind='exploration',
                            name_slug=name_slug)
    target = _proposal_target(project_id, candidate['scope_tag'], 'exploration',
                              candidate['exact'], name_slug)
    return body, target


def _render_preference(project_id: str, project: dict,
                       candidate: dict, *, provider: str | None = None) -> tuple[str | None, Path]:
    model = _provider_model(provider)
    instruction = _PREFERENCE_PROMPT_PREAMBLE
    evid_lines = []
    for s in candidate['evidence_signals'][:10]:
        evid_lines.append(
            f"  - Session {s.get('sid', '')} ({s.get('ts', '')}): "
            f"\"{s.get('evidence_quote', '')[:300]}\""
        )
    # NB: deliberately do NOT pass recurrence counts here — preferences are
    # valid at recurrence 1, and surfacing "exact=1" cued the model to refuse
    # ("single observation, not a recurring preference"). Recurrence is a
    # ranking/confidence signal recorded in frontmatter, not a generation gate.
    body_in = (
        "Summary signals:\n" +
        '\n'.join(f"  - {s.get('summary', '')}"
                  for s in candidate['evidence_signals'][:10]) + "\n\n"
        "Evidence quotes:\n" + '\n'.join(evid_lines)
    )
    try:
        out = _model_call(provider, project, model, instruction, body_in)
    except Exception as e:
        # Swallowed, but a timeout, a quota error and a missing CLI must
        # not look like the model declining: say which it was, and hand
        # back the marker the caller counts as render_error (ML31).
        if _log:
            _log(f"[distiller] render preference model call failed for "
                 f"{project_id} ({candidate['exact'][:8]}): {e}", flush=True)
        return None, _RENDER_CALL_FAILED
    if _is_refusal(out):
        return None, Path()
    name_slug = _extract_name_from_frontmatter(out) or f"preference-{candidate['exact'][:8]}"
    body = _wrap_skill_body(out, project_id, candidate, kind='preference',
                            name_slug=name_slug)
    target = _proposal_target(project_id, candidate['scope_tag'], 'preference',
                              candidate['exact'], name_slug)
    return body, target


def reframe_exploration_to_skill(directory: str) -> dict | None:
    """Reframe a human-selected _proposed/ EXPLORATION into a TRIGGER+procedure
    SKILL (FIX 2a — the exploration→skill bridge).

    This is the sanctioned form of the exploration→skill path. The naive
    "install the exploration body as-is" version was tested and rejected
    2026-06-06 (it flooded sessions with question-shaped junk). Here an LLM
    reframe INVERTS the past-tense diagnostic Q&A into a forward-looking
    recognize→act procedure, and a strict REFUSE bar drops explorations that
    carry no reusable procedure.

    Returns {name, description, body} for the promote endpoint to install via
    skills.write_skill, or None on refuse / error / not-an-exploration.
    Best-effort; never raises. Does NOT mutate state — the caller installs +
    marks promoted.
    """
    try:
        art = read_proposed_artifact(directory)
    except Exception:
        return None
    if art is None or art.get('kind') != 'exploration':
        return None
    model = _provider_model(None)
    body_in = (
        "EXPLORATION record to reframe:\n\n"
        f"Title: {art.get('description', '')}\n\n"
        f"{art.get('body', '')}"
    )
    try:
        out = cast(Callable[[str, str, str], str], _scribe_call)(
            model, _REFRAME_EXPLORATION_TO_SKILL_PREAMBLE, body_in)
    except Exception as e:
        if _log:
            _log(f"[distiller] reframe model call failed for {directory}: {e}",
                 flush=True)
        return None
    if _is_refusal(out):
        return None
    text = _strip_code_fences(out)
    if not text.strip():
        return None
    fm, sk_body = _split_frontmatter(text)
    if not sk_body.strip():
        return None
    name = (_extract_name_from_frontmatter(text)
            or art.get('name') or f"reframed-{(art.get('exact') or '')[:8]}")
    # A short/degenerate frontmatter description (e.g. a bare section title
    # like "Operating procedure" left over from a mis-parsed header — see
    # _split_frontmatter) must fall through to the body instead of installing
    # verbatim; mirrors the same guard in read_proposed_artifact (2026-07-16:
    # a `description: "Why"` artifact overwrote a good skill's trigger).
    fm_desc = (fm.get('description', '') or '').strip()
    if len(fm_desc) < 12:
        fm_desc = ''
    desc = (fm_desc or _first_substantial_line(sk_body)
            or _first_heading(sk_body) or name.replace('-', ' '))
    return {'name': name, 'description': desc, 'body': sk_body}


def _build_evidence_block(signals: list[dict]) -> str:
    """Render evidence signals as model input."""
    lines = []
    for s in signals[:10]:  # cap at 10 evidence sessions per render
        lines.append(f"  Session {s.get('sid', '')} ({s.get('ts', '')}):")
        lines.append(f"    phrase: {s.get('phrase', '')}")
        if s.get('summary'):
            lines.append(f"    summary: {s.get('summary')}")
        if s.get('problem'):
            lines.append(f"    problem: {cast(str, s.get('problem'))[:400]}")
        if s.get('resolution'):
            lines.append(f"    resolution: {cast(str, s.get('resolution'))[:600]}")
        if s.get('evidence_quote'):
            lines.append(f"    quote: \"{s.get('evidence_quote', '')[:300]}\"")
        if s.get('question'):
            lines.append(f"    question: {s.get('question')}")
        if s.get('outcome'):
            lines.append(f"    outcome: {cast(str, s.get('outcome'))[:200]}")
    return '\n'.join(lines)


def _extract_name_from_frontmatter(text: str) -> str | None:
    """Pull the `name:` field from the frontmatter, and only from there.

    ML33: this used to search the whole model output, so a `name: x` line
    anywhere in the body (an example, a quoted config) named the artifact,
    and the promote then installed under that name. Frontmatter here is
    what `_split_frontmatter` reads: the `---` block at the top (inside a
    wrapping code fence or not), or the bare `name:` / `description:` header
    the model sometimes writes at the very top without the fence lines.
    """
    if not text:
        return None
    fm, _body = _split_frontmatter(_strip_code_fences(text))
    name = str(fm.get('name') or '').strip()
    return _slug(name) if name else None


def _strip_code_fences(text: str) -> str:
    """Remove a single surrounding ```lang … ``` fence the model sometimes wraps
    the whole artifact in. The body should be raw markdown, not a fenced code
    block — the fence leaked into PREFERENCE.md/SKILL.md artifacts as a visible
    ```markdown wrapper."""
    t = (text or '').strip()
    if t.startswith('```'):
        nl = t.find('\n')
        if nl != -1:
            t = t[nl + 1:]          # drop the opening ``` / ```markdown line
        if t.rstrip().endswith('```'):
            t = t.rstrip()[:-3]     # drop the closing fence
    return t.strip()


def _wrap_skill_body(model_output: str, project_id: str, candidate: dict,
                     kind: str, name_slug: str) -> str:
    """Inject required frontmatter fields if the model omitted them.

    Required: extraction_scope, extraction_fingerprint_exact,
    extraction_fingerprint_coarse, evidence_session_ids,
    recurrence_count_exact, recurrence_count_coarse, provenance,
    source_session, created_at, kind, name.
    """
    sids = [s.get('sid', '') for s in candidate['evidence_signals']]
    source_session = sids[0] if sids else ''
    fm = {
        'kind': kind,
        'name': name_slug,
        'extraction_scope': candidate['scope_tag'],
        'extraction_fingerprint_exact': candidate['exact'],
        'extraction_fingerprint_coarse': candidate['coarse'],
        'evidence_session_ids': sids,
        'evidence_window_days': int(_cfg('distiller_window_days', 30)),
        'recurrence_count_exact': candidate['recurrence_exact'],
        'recurrence_count_coarse': candidate['recurrence_coarse'],
        'provenance': 'distilled',
        # Who witnessed the evidence. 'unattended' = at least one steward cycle
        # (no human in the room). Load-bearing: the read-floor refuses to feed
        # an unattended-origin artifact back into an unattended consumer, which
        # is what stops the steward from training itself. See _UNATTENDED_LOOP_RULE.
        'origin': ('unattended' if candidate.get('unattended')
                   else 'interactive'),
        'source_session': source_session,
        'created_at': cast(Callable[[], str], _now_iso)() or '',
    }
    # If the model already produced frontmatter, splice our required fields
    text = _strip_code_fences(model_output)
    if text.startswith('---'):
        end = text.find('\n---', 4)
        if end >= 0:
            existing = text[4:end].strip()
            body = text[end + 4:].lstrip('\n')
            merged_fm = _merge_frontmatter(existing, fm)
            return f"---\n{merged_fm}\n---\n\n{body}\n"
    fm_lines = _dump_frontmatter(fm)
    return f"---\n{fm_lines}\n---\n\n{text}\n"


def _dump_frontmatter(fm: dict) -> str:
    """Simple YAML serialization for our flat frontmatter shape."""
    lines = []
    for k, v in fm.items():
        if isinstance(v, list):
            if not v:
                lines.append(f"{k}: []")
            else:
                items = ', '.join(json.dumps(x, ensure_ascii=False) for x in v)
                lines.append(f"{k}: [{items}]")
        elif isinstance(v, (int, float)):
            lines.append(f"{k}: {v}")
        elif v is None:
            lines.append(f"{k}: null")
        else:
            lines.append(f"{k}: {json.dumps(str(v), ensure_ascii=False)}")
    return '\n'.join(lines)


def _merge_frontmatter(existing: str, override: dict) -> str:
    """Replace any duplicate keys in existing with override; append new keys."""
    seen = set()
    keep = []
    for ln in existing.splitlines():
        if ':' not in ln:
            keep.append(ln)
            continue
        k = ln.split(':', 1)[0].strip()
        if k in override:
            seen.add(k)
            continue  # skip — we'll write override below
        keep.append(ln)
    parts = list(keep)
    for k, v in override.items():
        if isinstance(v, list):
            items = ', '.join(json.dumps(x, ensure_ascii=False) for x in v)
            parts.append(f"{k}: [{items}]")
        elif isinstance(v, (int, float)):
            parts.append(f"{k}: {v}")
        elif v is None:
            parts.append(f"{k}: null")
        else:
            parts.append(f"{k}: {json.dumps(str(v), ensure_ascii=False)}")
    return '\n'.join(parts)


# ── Endpoint handlers (called by server.py Flask routes) ─────────────────────

def record_push(project_id: str, body: dict) -> tuple[dict, int]:
    """POST /api/project/<id>/distiller/record-push handler.

    Body shape (D6 + Seat 1/3 C-G):
      {"phrase": "<verb-noun-modifier>", "kind": "skill|exploration|preference",
       "decision": "no|later"}

    Server-side re-normalizes the phrase through the closed-vocab
    fingerprint function (single source of truth) so in-session agent
    output and silent Distiller use the same fingerprint key.

    Returns (json_dict, http_status).
    """
    if not _distiller_should_proceed(project_id, 'record_push'):
        return {'accepted': False, 'reason': 'distiller_disabled'}, 200
    phrase = _normalize_phrase((body or {}).get('phrase', ''))
    kind = (body or {}).get('kind', '')
    decision = (body or {}).get('decision', '')
    if kind not in ('skill', 'exploration', 'preference'):
        return {'accepted': False, 'reason': 'invalid_kind'}, 400
    if decision not in ('no', 'later'):
        return {'accepted': False, 'reason': 'invalid_decision'}, 400
    fp = fingerprint(phrase)
    if fp is None:
        return {'accepted': False, 'reason': 'oov_phrase'}, 400
    exact, coarse = fp
    key = f"{exact}:{kind}"
    try:
        return _record_push_decision(project_id, key, kind, decision, exact, coarse)
    except _stats_file.SkillStatsUnreadable as e:
        # The decision was NOT recorded; saying "accepted" would be a "no"
        # that binds nothing (ML8). The file is left exactly as it is.
        return {'accepted': False, 'reason': 'stats_unreadable', 'detail': e.reason}, 503


def _record_push_decision(project_id: str, key: str, kind: str, decision: str,
                          exact: str, coarse: str) -> tuple[dict, int]:
    with _get_skill_stats_lock(project_id):
        stats = _read_skill_stats_for_update(project_id)
        if decision == 'no':
            stats.setdefault('suppressions', {})[key] = {
                'decided_at': cast(Callable[[], str], _now_iso)(),
                'decision': 'no',
            }
        else:  # later
            # Compute current count to decide wait threshold
            window_days = int(_cfg('distiller_window_days', 30))
            window_sigs = _filter_window(stats.get('signals', []), window_days)
            cur_count = max(
                sum(1 for s in window_sigs
                    if s.get('kind') == ('topic' if kind == 'skill' else kind)
                    and s.get('exact') == exact),
                sum(1 for s in window_sigs
                    if s.get('kind') == ('topic' if kind == 'skill' else kind)
                    and s.get('coarse') == coarse),
            )
            stats.setdefault('suppressions', {})[key] = {
                'decided_at': cast(Callable[[], str], _now_iso)(),
                'decision': 'later',
                'wait_until_recurrence': cur_count + 1,
            }
        _write_skill_stats(project_id, stats)
    return {'accepted': True, 'exact': exact, 'coarse': coarse}, 200


def get_distiller_stats(project_id: str) -> dict:
    """GET /api/project/<id>/distiller-stats handler."""
    unreadable = ''
    try:
        stats = _read_skill_stats(project_id)
    except _stats_file.SkillStatsUnreadable as e:
        # A view only reads: the file is left as it is, and the zeros below are
        # labelled as "could not read", not reported as a clean store (ML8).
        stats, unreadable = _empty_stats(), e.reason
    window_days = int(_cfg('distiller_window_days', 30))
    window_sigs = _filter_window(stats.get('signals', []), window_days)
    cap = int(_cfg('distiller_cost_cap_tokens_per_project_per_day', 100000))
    # Compute fingerprints_near_threshold (Seat 1 Cond 3 inherited telemetry)
    project = _load_project(project_id) if _load_project else None
    min_rec = int(_pcfg(project, 'distiller_min_recurrence', 3))
    exact_counts: dict[tuple[str, str], set[str]] = {}
    coarse_counts: dict[tuple[str, str], set[str]] = {}
    for s in window_sigs:
        k = s.get('kind', 'topic')
        exact_counts.setdefault((k, s.get('exact', '')), set()).add(s.get('sid', ''))
        coarse_counts.setdefault((k, s.get('coarse', '')), set()).add(s.get('sid', ''))
    near = sum(
        1 for (k, e), sids in exact_counts.items()
        if (min_rec - 2) <= len(sids) < min_rec
    )
    return {
        'project_id': project_id,
        'window_days': window_days,
        'signals_in_window': len(window_sigs),
        'counters': stats.get('counters', {}),
        'cost': stats.get('cost', {}),
        'cap': cap,
        'cap_hits': stats.get('cap_hits', 0),
        'fingerprints_near_threshold': near,
        'suppressions': len(stats.get('suppressions', {})),
        'outbox_entries': len(stats.get('outbox', {})),
        'last_walk_ts': stats.get('last_walk_ts'),
        'stats_unreadable': unreadable,
    }


def list_proposed() -> list[dict]:
    """GET /api/distiller/_proposed handler. Walks the unified _proposed/
    layout (global/ + <project_id>/) AND tolerates legacy flat entries
    per §3.0 (D13).
    """
    if _skills_root is None:
        return []
    out = []
    proposed = _skills_root / '_proposed'
    if not proposed.exists():
        return out
    # Walk both new layout (global/ + <project_id>/) and legacy flat
    for entry in proposed.iterdir():
        if not entry.is_dir():
            continue
        name = entry.name
        if name in ('global',) or _is_valid_project_id(name):
            # New layout: <scope>/<ts-hash-slug>/<kind>.md
            scope = 'cross-project' if name == 'global' else name
            for sub in entry.iterdir():
                if not sub.is_dir():
                    continue
                meta = _read_proposed_meta(sub, scope=scope)
                if meta:
                    out.append(meta)
        else:
            # Legacy flat _proposed/<sid>/ entry — surface as uncategorized
            meta = _read_proposed_meta(entry, scope='uncategorized')
            if meta:
                out.append(meta)
    # Sort newest first by created_at
    out.sort(key=lambda d: d.get('created_at', ''), reverse=True)
    return out


_RE_EXPL_STOP = frozenset((
    'the', 'and', 'for', 'why', 'are', 'was', 'were', 'how', 'does', 'did',
    'what', 'when', 'with', 'this', 'that', 'from', 'into', 'has', 'have',
    'not', 'all', 'any', 'but', 'can', 'its', 'our', 'out', 'use', 'using',
    'a', 'an', 'is', 'it', 'in', 'on', 'of', 'to', 'do', 'be',
))


def _expl_tokens(s: str) -> set[str]:
    """Lowercased content tokens (len ≥ 3, stopwords dropped) for overlap
    scoring. Used by the exploration read-floor ranker."""
    out = set()
    for w in re.split(r'[^a-z0-9]+', (s or '').lower()):
        if len(w) >= 3 and w not in _RE_EXPL_STOP:
            out.add(w)
    return out


def exploration_read_floor(project_id: str, task: str,
                           topk: int = 2,
                           consumer_unattended: bool = False) -> list[dict]:
    """Rank past EXPLORATION.md proposals by keyword overlap with `task` and
    return the top-K as {name, path, snippet} for read-floor injection into
    _build_agent_context.

    This is the loop-closer: explorations the Distiller captured are otherwise
    write-only in _proposed/. Surfacing the relevant ones back into a new
    session's context is what turns the pipeline from a journal into learning
    (the agent reuses prior exploration instead of re-deriving it).

    _UNATTENDED_LOOP_RULE — a human must be on at least ONE side of every
    learning loop. Explorations reach this read-floor with NO promotion step:
    nobody approves them, they flow straight from one session's transcript into
    the next session's context. That is acceptable while a human watches the
    consumer and can catch a bad one. It is NOT acceptable when both ends are
    autonomous: a steward cycle distils its own transcript into an exploration,
    the next steward cycle reads it back as established fact, and the system
    trains on its own output with no ground truth anywhere in the circuit.
    Drift becomes self-reinforcing and nobody is there to see it.

    So when the CONSUMER is unattended (`consumer_unattended` — a steward
    cycle), artifacts whose evidence came from unattended sessions
    (`origin: unattended`) are filtered out. A steward still reads everything
    human sessions produced, and human sessions still read everything the
    steward produced. Only the closed autonomous circuit is cut.

    Scope: the project's own explorations PLUS cross-project (global) ones —
    matching the cross-project-default learning philosophy. Best-effort;
    never raises (returns [] on any failure).
    """
    if _skills_root is None or not task or topk < 1:
        return []
    try:
        qt = _expl_tokens(task)
        if not qt:
            return []
        # Loop-health telemetry: count every real readback query (task with
        # content tokens) and every query that actually injects a hit.
        # hit_rate = readback_hit / readback_query proves the loop-closer earns
        # its context cost. Best-effort; _increment_counters never raises.
        # ML25: the three counters are tallied here and written ONCE below.
        # Each bump rewrites the whole sidecar, and this runs at every dispatch.
        tally = {'readback_query': 1}
        scored = []
        try:
            # ML25: only this project's and the global scope directory are
            # opened, and only artifacts changed since the last dispatch read.
            for meta in _readback_candidates(project_id):
                if meta.get('kind') != 'exploration':
                    continue
                if meta.get('scope') not in (project_id, 'cross-project'):
                    continue
                # _UNATTENDED_LOOP_RULE — no autonomous→autonomous circuit.
                # Artifacts predating the `origin:` stamp have no provenance;
                # treat them as unattended (fail closed) when the consumer is
                # a steward.
                if consumer_unattended and meta.get('origin') != 'interactive':
                    tally['readback_blocked_unattended'] = (
                        tally.get('readback_blocked_unattended', 0) + 1)
                    continue
                name = meta.get('name', '') or ''
                score = len(qt & _expl_tokens(name.replace('-', ' ')))
                if score <= 0:
                    continue
                scored.append((score, meta.get('created_at', ''), meta))
            if scored:
                tally['readback_hit'] = 1
        finally:
            _increment_counters(project_id, tally)
        if not scored:
            return []
        # Highest overlap first, recency as tie-breaker.
        scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
        out = []
        for _score, _ts, meta in scored[:topk]:
            out.append({
                'name': meta.get('name', ''),
                'path': meta.get('path', ''),
                'scope': meta.get('scope', ''),
                'snippet': _exploration_snippet(meta.get('path', '')),
            })
        return out
    except Exception:
        return []


def _readback_candidates(project_id: str) -> list[dict]:
    """The artifacts the exploration read-floor may consider for `project_id`:
    its own and the global ones, frontmatter only (ML25)."""
    return _readback_scan.in_scope_artifacts(
        cast(Path, _skills_root) / '_proposed', project_id,
        _is_valid_project_id, _split_frontmatter)


def _exploration_snippet(path: str, limit: int = 320) -> str:
    """Compact gist from an EXPLORATION.md body: the title line plus the start
    of the first prose paragraph, frontmatter stripped. Capped at `limit`."""
    try:
        text = Path(path).read_text(encoding='utf-8', errors='replace')
    except Exception:
        return ''
    if text.startswith('---'):
        end = text.find('\n---', 4)
        if end >= 0:
            text = text[end + 4:]
    title = ''
    body_lines = []
    for ln in text.splitlines():
        s = ln.strip()
        if not s:
            continue
        if s.startswith('#') and not title:
            title = s.lstrip('# ').strip()
            continue
        if not s.startswith('#'):
            body_lines.append(s)
        if len(' '.join(body_lines)) > limit:
            break
    gist = ' '.join(body_lines)[:limit]
    parts = [p for p in (title, gist) if p]
    return ' | '.join(parts)


_ARTIFACT_KINDS = ('skill', 'exploration', 'preference', 'update')


def loop_health() -> dict:
    """Global learning-loop health snapshot — the self-detection layer.

    Aggregates the per-project _skill_stats.json counters and the _proposed/
    queue census into the four loop-health signals we agreed to watch
    (2026-06-05): generation rate, refuse rate, readback hit-rate, and queue
    staleness. Emits an ``alerts`` list of human-readable flags so a degraded
    leg surfaces on its own instead of being found by hand (the REFUSE bug sat
    undetected precisely because nothing watched these numbers).

    Read-only: never writes _skill_stats.json, never raises (returns a partial
    snapshot with an error note on failure). Caller (server endpoint) may
    enrich queue timestamps with day-age math.
    """
    snap = {
        'generation': {},      # per kind: {proposed, refused, refuse_rate,
                               #            render_errors, render_error_rate}
        'readback': {'queries': 0, 'hits': 0, 'hit_rate': None},
        'queue': {'total': 0, 'by_kind': {}, 'by_scope': {},
                  'oldest_created_at': None, 'newest_created_at': None},
        'extraction': {'errors': 0, 'vocabulary_miss': 0},
        'projects_seen': 0,
        'alerts': [],
    }
    # ── Sum counters across every project sidecar ────────────────────────────
    agg: Counter = Counter()
    all_vocab_misses: list[dict] = []
    try:
        if _data_root is not None:
            for p in _data_root.glob('*_skill_stats.json'):
                snap['projects_seen'] += 1
                try:
                    stats = json.loads(p.read_text(encoding='utf-8') or '{}')
                except Exception:
                    continue
                for k, v in (stats.get('counters', {}) or {}).items():
                    try:
                        agg[k] += int(v)
                    except Exception:
                        pass
                all_vocab_misses.extend(stats.get('vocab_misses', []) or [])
    except Exception as e:
        snap['alerts'].append(f"counter aggregation failed: {e!r}")

    for kind in _ARTIFACT_KINDS:
        proposed = agg.get(f'proposed:{kind}', 0)
        refused = agg.get(f'render_refuse:{kind}', 0)
        # ML31: a failed model call is not an answer, so it is neither in
        # `refused` nor in the refuse rate's denominator. It is shown as
        # its own number and its own rate over every attempt.
        errors = agg.get(f'render_error:{kind}', 0)
        denom = proposed + refused
        attempts = denom + errors
        snap['generation'][kind] = {
            'proposed': proposed,
            'refused': refused,
            'refuse_rate': round(refused / denom, 3) if denom else None,
            'render_errors': errors,
            'render_error_rate': (round(errors / attempts, 3)
                                  if attempts else None),
        }
    snap['readback']['queries'] = agg.get('readback_query', 0)
    snap['readback']['hits'] = agg.get('readback_hit', 0)
    if snap['readback']['queries']:
        snap['readback']['hit_rate'] = round(
            snap['readback']['hits'] / snap['readback']['queries'], 3)
    snap['extraction']['errors'] = (
        agg.get('extraction_error', 0) + agg.get('extraction_parse_error', 0))
    snap['extraction']['vocabulary_miss'] = agg.get('vocabulary_miss', 0)
    # Surface WHICH phrases/tokens the closed vocab dropped (sampled going
    # forward via _record_vocab_miss) so the vocab can be grown from real data.
    # Lifetime `vocabulary_miss` counts all-time; these samples are the most
    # recent _VOCAB_MISS_CAP per project, so they lag the cumulative count.
    snap['extraction']['vocab_miss_sampled'] = len(all_vocab_misses)
    snap['extraction']['vocab_miss_top_phrases'] = Counter(
        m.get('phrase', '') for m in all_vocab_misses if m.get('phrase')
    ).most_common(15)
    snap['extraction']['vocab_miss_oov_verbs'] = Counter(
        m.get('token', '') for m in all_vocab_misses
        if m.get('reason') == 'oov_verb' and m.get('token')
    ).most_common(15)
    snap['extraction']['vocab_miss_oov_nouns'] = Counter(
        m.get('token', '') for m in all_vocab_misses
        if m.get('reason') == 'oov_noun' and m.get('token')
    ).most_common(15)

    # ── _proposed/ queue census ──────────────────────────────────────────────
    try:
        proposed_items = list_proposed()
    except Exception:
        proposed_items = []
    snap['queue']['total'] = len(proposed_items)
    for it in proposed_items:
        k = it.get('kind', 'unknown')
        sc = it.get('scope', 'unknown')
        snap['queue']['by_kind'][k] = snap['queue']['by_kind'].get(k, 0) + 1
        snap['queue']['by_scope'][sc] = snap['queue']['by_scope'].get(sc, 0) + 1
        ca = it.get('created_at', '') or ''
        if ca:
            if (snap['queue']['oldest_created_at'] is None
                    or ca < snap['queue']['oldest_created_at']):
                snap['queue']['oldest_created_at'] = ca
            if (snap['queue']['newest_created_at'] is None
                    or ca > snap['queue']['newest_created_at']):
                snap['queue']['newest_created_at'] = ca

    # ── Derived alerts (the self-detection signal) ───────────────────────────
    gen = snap['generation']
    expl_proposed = gen['exploration']['proposed']
    pipeline_alive = expl_proposed > 0 or snap['queue']['total'] > 0
    # A whole artifact kind never being produced while explorations flow is the
    # structural signal — SKILL flatline was the REFUSE-bug signature; PREFERENCE
    # has never once fired (recurrence-3 bar likely too high for single-task
    # sessions, the same problem that killed Phase 1).
    # With `distiller_write_lessons` off, skills and preferences are not made
    # and their queue is not fed, so neither leg can be "flatlined", refusing,
    # or "nothing leaves the queue": those three alerts are skipped for them.
    lessons = _write_lessons()
    for kind in _LESSON_KINDS if lessons else ():
        if gen[kind]['proposed'] == 0 and pipeline_alive:
            snap['alerts'].append(
                f"{kind} generation flatlined: 0 {kind.upper()} artifacts "
                f"proposed globally while {expl_proposed} explorations flowed "
                f"- check render_refuse:{kind}, render_error:{kind} and the "
                f"recurrence threshold.")
    # High refuse rate on any kind with enough samples to be real.
    for kind in _ARTIFACT_KINDS:
        if kind in _LESSON_KINDS and not lessons:
            continue
        g = gen[kind]
        if g['refuse_rate'] is not None and g['refuse_rate'] >= 0.5 \
                and g['refused'] >= 3:
            snap['alerts'].append(
                f"high refuse rate for {kind}: "
                f"{int(g['refuse_rate'] * 100)}% ({g['refused']} refused / "
                f"{g['proposed'] + g['refused']} attempts).")
    # Failed model calls (ML31). They used to reach this list inside the
    # refuse rate; counted apart, they need their own line or they are gone
    # from the one place a person looks. No rate bar: three failed calls
    # mean the engine, the quota or the CLI needs a look whatever the ratio.
    for kind in _ARTIFACT_KINDS:
        if kind in _LESSON_KINDS and not lessons:
            continue
        g = gen[kind]
        if g['render_errors'] >= 3:
            snap['alerts'].append(
                f"{g['render_errors']} {kind} model calls failed "
                f"({int((g['render_error_rate'] or 0) * 100)}% of "
                f"{g['proposed'] + g['refused'] + g['render_errors']} "
                f"attempts). These are timeouts, quota or CLI errors, not "
                f"refusals: see the server log for 'model call failed'.")
    # Readback rarely hitting — the loop-closer isn't earning its context cost.
    rb = snap['readback']
    if rb['queries'] >= 10 and rb['hit_rate'] is not None and rb['hit_rate'] < 0.2:
        snap['alerts'].append(
            f"readback hit-rate low: {int(rb['hit_rate'] * 100)}% over "
            f"{rb['queries']} queries - explorations rarely match live tasks.")
    # Promotion backlog: only PROMOTABLE artifacts (skill/preference/update) need
    # a human decision. Explorations are excluded — they have no promote action
    # (the readback surfaces them silently) and only need occasional pruning, so
    # counting them fired a perpetual false "nothing leaves the queue" alarm even
    # while promotion was actively draining the real backlog.
    by_kind = snap['queue'].get('by_kind', {}) or {}
    promotable_backlog = snap['queue']['total'] - int(by_kind.get('exploration', 0))
    if lessons and promotable_backlog >= 10:
        snap['alerts'].append(
            f"promotion backlog: {promotable_backlog} promotable artifacts "
            f"(skill/preference) queued in _proposed/ awaiting human review.")
    return snap


# ── Promotion / rejection (the human-promotes leg — step 3) ──────────────────
# The Distiller proposes into _proposed/; promotion and rejection are always a
# deliberate human action ("MC owns, agent proposes, human promotes"). Promote
# installs the artifact as a real SKILL.md (server-side, via skills.write_skill)
# and moves the proposal to _promoted/; reject writes a suppression marker so
# the Distiller won't re-propose and moves it to _rejected/. Both buckets are
# siblings of _proposed/ (NEVER under it — _is_valid_project_id would match an
# underscore name and list_proposed() would re-surface the contents).


def _is_within_proposed(directory: str) -> Path | None:
    """Resolve `directory` and confirm it sits strictly under _proposed/.
    Path-traversal guard for the promote/reject endpoints (client supplies the
    path). Returns the resolved Path or None."""
    if _skills_root is None or not directory:
        return None
    try:
        root = (_skills_root / '_proposed').resolve()
        d = Path(directory).resolve()
        if d != root and root in d.parents:
            return d
    except Exception:
        return None
    return None


_RE_UNFENCED_FM_LINE = re.compile(r'^(name|description):\s*(.*)$')


def _split_frontmatter(text: str) -> tuple[dict, str]:
    fm = _parse_frontmatter(text)
    if text.startswith('---'):
        end = text.find('\n---', 4)
        if end >= 0:
            return fm, text[end + 4:].lstrip('\n')
        return fm, text
    # The model sometimes omits the `---` fence and emits a bare
    # `name: ...` / `description: ...` header directly at the top. Without
    # this, that header survives untouched as body text, and the caller's
    # own real frontmatter (written later, from the correctly-extracted
    # name) gets prepended IN FRONT of it — a duplicate header baked into
    # the installed skill (2026-08-15: 3/11 reframed-skill soak cohort —
    # scanner-zero-detections-diagnosis, distinguish-health-timeout-from-
    # outage, metric-denominator-audit — un-triggerable this way, their
    # real description stuck unparsed in the body under a bogus one).
    lines = text.splitlines()
    i = 0
    unfenced: dict = {}
    while i < len(lines):
        stripped = lines[i].strip()
        if not stripped:
            i += 1
            continue
        m = _RE_UNFENCED_FM_LINE.match(stripped)
        if not m:
            break
        unfenced[m.group(1)] = m.group(2).strip().strip('"').strip("'")
        i += 1
    if unfenced:
        return unfenced, '\n'.join(lines[i:]).lstrip('\n')
    return fm, text


def _first_heading(body: str) -> str:
    for ln in body.splitlines():
        s = ln.strip()
        if s.startswith('#'):
            return s.lstrip('# ').strip()
    return ''


def _first_substantial_line(body: str, min_len: int = 12) -> str:
    """First line (heading or plain prose) long enough to serve as a
    description. Preference bodies open with a plain title line — e.g.
    "Use Clayrune's native learning-item system..." — followed by a
    '## Why' section; _first_heading alone lands on "Why"."""
    for ln in (body or '').splitlines():
        s = ln.strip().lstrip('#').strip()
        if len(s) >= min_len:
            return s[:300]
    return ''


def read_proposed_artifact(directory: str) -> dict | None:
    """Read one _proposed/ artifact directory into a flat dict for promotion.

    Returns {path, directory, scope_dir, project_id, kind, name, description,
    body, exact, coarse, scope, source_session} or None (not found / outside
    _proposed/). `project_id` is the owning project for suppression, derived
    from the <scope_dir> path segment (None for the global/cross-project bucket).
    """
    d = _is_within_proposed(directory)
    if d is None or not d.is_dir():
        return None
    try:
        scope_dir = d.parent.name
        pid = scope_dir if (scope_dir != 'global'
                            and _is_valid_project_id(scope_dir)) else None
        for f in sorted(d.iterdir()):
            if not f.is_file() or not f.name.endswith('.md'):
                continue
            text = f.read_text(encoding='utf-8', errors='replace')
            fm, body = _split_frontmatter(text)
            kind = fm.get('kind', f.stem.lower())
            name = fm.get('name', d.name)
            # SKILL artifacts carry a TRIGGER description; explorations /
            # preferences don't, so synthesize one from the first heading or
            # the slug (the user can edit after promotion).
            # A DEGENERATE frontmatter description must fall through too:
            # one 2026-07-09 artifact carried `description: "Why"` (a section
            # heading captured at render time), which survived promotion and
            # overwrote a good installed skill's description on 2026-07-16 —
            # a loadout entry whose description is "Why" can never trigger.
            fm_desc = (fm.get('description', '') or '').strip()
            if len(fm_desc) < 12:
                fm_desc = ''
            desc = (fm_desc or _first_substantial_line(body)
                    or _first_heading(body) or name.replace('-', ' '))
            return {
                'path': str(f),
                'directory': str(d),
                'scope_dir': scope_dir,
                'project_id': pid,
                'kind': kind,
                'name': name,
                'description': desc,
                'body': body,
                'exact': fm.get('extraction_fingerprint_exact', ''),
                'coarse': fm.get('extraction_fingerprint_coarse', ''),
                'scope': fm.get('extraction_scope', ''),
                'source_session': fm.get('source_session', ''),
            }
    except Exception:
        return None
    return None


def _suppress_artifact(art: dict, source: str) -> bool:
    """Write a `decision: no` suppression keyed {exact}:{kind} so the Distiller
    won't re-propose a promoted/rejected artifact.

    A cross-project (global) artifact has no owning project, and the v1 code
    simply gave up on it (`if not (pid and ...): return False`) — so rejecting
    a global artifact recorded NOTHING and the Distiller re-proposed it on the
    next recurrence. Live consequence: `preference-1ba8d678` sat in `_rejected/`
    AND in `~/.claude/skills/` at the same time (2026-07-11). "No" has to be
    durable or the human gate is theatre. Global rejections now land in the
    reserved `_GLOBAL_SUPPRESSION_PID` stats file, which every project consults
    via `_is_suppressed`.
    """
    pid = art.get('project_id') or _GLOBAL_SUPPRESSION_PID
    exact, kind = art.get('exact'), art.get('kind')
    if not (exact and kind):
        return False
    try:
        key = f"{exact}:{kind}"
        with _get_skill_stats_lock(pid):
            stats = _read_skill_stats_for_update(pid)
            stats.setdefault('suppressions', {})[key] = {
                'decided_at': _now_iso() if _now_iso else '',
                'decision': 'no',
                'source': source,
            }
            _write_skill_stats(pid, stats)
        return True
    except Exception as e:
        if _log:
            _log(f"[distiller] rejection of {key} was NOT recorded for {pid}: {e}")
        return False


def _relocate_proposed(directory: str, bucket: str) -> bool:
    """Move a proposal dir to a sibling bucket (_promoted/ or _rejected/).
    Best-effort; never raises."""
    d = _is_within_proposed(directory)
    if d is None or not d.is_dir() or _skills_root is None:
        return False
    try:
        dest_root = _skills_root / bucket
        dest_root.mkdir(parents=True, exist_ok=True)
        dest = dest_root / d.name
        if dest.exists():
            dest = dest_root / f"{d.name}-{d.stat().st_mtime_ns}"
        d.rename(dest)
        return True
    except Exception:
        return False


def mark_promoted(directory: str) -> dict:
    """Post-install bookkeeping: suppress re-proposal + move to _promoted/.
    Called by the promote endpoint AFTER skills.write_skill succeeds."""
    art = read_proposed_artifact(directory)
    if art is None:
        return {'ok': False, 'reason': 'not_found'}
    suppressed = _suppress_artifact(art, 'ui_promote')
    moved = _relocate_proposed(directory, '_promoted')
    return {'ok': moved, 'suppressed': suppressed}


def reject_proposed(directory: str) -> dict:
    """Reject a proposal: suppress re-proposal + move to _rejected/."""
    art = read_proposed_artifact(directory)
    if art is None:
        return {'ok': False, 'reason': 'not_found'}
    suppressed = _suppress_artifact(art, 'ui_reject')
    moved = _relocate_proposed(directory, '_rejected')
    return {'ok': moved, 'suppressed': suppressed,
            'kind': art['kind'], 'name': art['name']}


_RE_PROJECT_ID = re.compile(r'^[a-z0-9_-]+$')


def _is_valid_project_id(s: str) -> bool:
    """D13 validation — project IDs writing to _proposed/<pid>/ must
    match this pattern. 'global' is reserved (not a valid project_id)."""
    if s == 'global':
        return False
    return bool(_RE_PROJECT_ID.match(s))


def _read_proposed_meta(d: Path, scope: str) -> dict | None:
    """Read frontmatter metadata from one proposal directory."""
    try:
        for f in d.iterdir():
            if not f.is_file() or not f.name.endswith('.md'):
                continue
            text = f.read_text(encoding='utf-8', errors='replace')
            fm, body = _split_frontmatter(text)
            # Human-readable title + gist so the review queue isn't a wall of
            # truncated slugs. The body's first heading is the real prose (e.g.
            # the full exploration question); the snippet is the opening finding.
            title = (fm.get('description', '') or _first_heading(body)
                     or fm.get('name', d.name).replace('-', ' '))
            # _exploration_snippet leads with the heading; the row shows `title`
            # separately, so drop the duplicated lead to leave just the gist.
            snippet = _exploration_snippet(str(f))
            if snippet and title and snippet.startswith(title):
                snippet = snippet[len(title):].lstrip(' |').strip()
            return {
                'path': str(f),
                'directory': str(d),
                'scope': scope,
                'kind': fm.get('kind', f.stem.lower()),
                'name': fm.get('name', d.name),
                'title': title,
                'snippet': snippet,
                'extraction_scope': fm.get('extraction_scope', scope),
                # 'interactive' | 'unattended' | '' (pre-stamp artifact).
                # exploration_read_floor fails CLOSED on anything but
                # 'interactive' when the consumer is a steward cycle.
                'origin': fm.get('origin', ''),
                'created_at': fm.get('created_at', ''),
                'evidence_session_ids': fm.get('evidence_session_ids', ''),
                'recurrence_count_exact':
                    fm.get('recurrence_count_exact', '1'),
                'recurrence_count_coarse':
                    fm.get('recurrence_count_coarse', '1'),
            }
    except Exception:
        return None
    return None


def _parse_frontmatter(text: str) -> dict:
    """Parse the leading YAML-ish frontmatter into a flat dict.

    Tolerant: missing frontmatter → empty dict; per-line `key: value`
    only. Lists are returned as the raw bracket-string for the UI to
    render.
    """
    if not text.startswith('---'):
        return {}
    end = text.find('\n---', 4)
    if end < 0:
        return {}
    out = {}
    for ln in text[4:end].splitlines():
        if ':' not in ln:
            continue
        k, v = ln.split(':', 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


# ── Module self-test entry (for tests/) ──────────────────────────────────────

def _vocab_lists():
    """Exposed for tests: the three closed lists as raw tuples."""
    return tuple(sorted(VERBS)), tuple(sorted(NOUNS)), tuple(sorted(MODIFIERS))
