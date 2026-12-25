"""Project Topics Digest — synthesize deduplicated topics from a project's chats.

A LOW-EFFORT agent review: gather per-chat signals (opening ask + Scribe recap +
turns + status) and run ONE cheap-model pass that clusters them into distinct
TOPICS. A subject discussed across many chats collapses to a single entry with a
gist — the unit the owner actually thinks in, not "one card per chat".

- Cache:  DATA_DIR/<pid>_topics.json        (topics + generated_at)
- State:  DATA_DIR/<pid>_topic_state.json   (per-topic done/archived, by slug)
  BOTH suffixes are registered in project_routes.EXCLUDED_SIDECAR_SUFFIXES so
  load_projects() never mistakes them for a project (the load-bearing DATA_DIR
  pollution rule).

Best-effort posture (same as Scribe/Distiller): a synthesis failure returns the
prior cache + an error field, and NEVER breaks the app.
"""

import json
import re
import threading
import time as _time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from flask import Blueprint, jsonify, request

from mc.atomic_json import write_json_atomic
from mc import state_file_aside as _aside  # ML36: a corrupt state file is kept, not written over

bp = Blueprint('topics_routes', __name__)

# ── wired by server.py (None until wire() runs) ──────────────────────────────
_scribe_call: Callable[..., Any] = None   # type: ignore[assignment]  # (model, instruction, body) -> text
_load_project: Callable[..., Any] = None  # type: ignore[assignment]
_recent_transcripts: Callable[..., Any] = None  # type: ignore[assignment]  # (path, limit)
_load_agent_log: Callable[..., Any] = None      # type: ignore[assignment]  # (project_id)
_DATA_DIR: Any = None
_MODEL = 'haiku'

_lock = threading.Lock()


# Turn-1 texts that are an operating prompt rather than a subject. Anchored to
# the canonical marker where one exists (`steward/fence.py: STEWARD_MARKER`);
# the rest are the recurring scheduled-run openers on this deployment. Matching
# is deliberately narrow — a false positive costs a chat its best seed.
_AUTOMATION_PROMPT_RE = re.compile(
    r'^\s*(\[steward cycle\]'
    r'|you are the clayrune night-shift'
    r'|campaign tracker\b'
    r'|\[scheduled\b)', re.I)


def _log(msg):
    """Module-local logger. Auto-refresh runs on a daemon thread with no request
    context, so a silent failure there would be invisible — this is the only way
    its skips and errors reach the log."""
    print(msg, flush=True)


def wire(*, scribe_call_fn, load_project_fn, recent_transcripts_fn,
         load_agent_log_fn, data_dir, model='haiku'):
    global _scribe_call, _load_project, _recent_transcripts, _load_agent_log, _DATA_DIR, _MODEL
    _scribe_call = scribe_call_fn
    _load_project = load_project_fn
    _recent_transcripts = recent_transcripts_fn
    _load_agent_log = load_agent_log_fn
    _DATA_DIR = Path(data_dir)
    _MODEL = model or 'haiku'


def _topics_path(pid):
    return _DATA_DIR / f'{pid}_topics.json'


def _state_path(pid):
    return _DATA_DIR / f'{pid}_topic_state.json'


def _slug(title):
    s = re.sub(r'[^a-z0-9]+', '-', (title or '').lower()).strip('-')
    return s[:60] or 'topic'


def _load_json(path, default):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return default      # not written yet: the ordinary first read
    except Exception as e:
        _log(f"[topics] {path.name} could not be read, using the default: {e}")
        return default


def _atomic_write(path, obj):
    """Best-effort save. Never raises; False (and a log line) when it failed."""
    try:
        write_json_atomic(path, obj, ensure_ascii=False)
        return True
    except Exception as e:
        _log(f"[topics] {path.name} could not be written: {e}")
        return False


def _gather_signals(project_id, limit=50):
    """Per-chat signals for the synthesizer, with trivial one-turn noise dropped."""
    p = _load_project(project_id)
    if not p:
        return []
    convos = _recent_transcripts(p.get('project_path', ''), limit=limit) or []
    log_by_csid = {}
    try:
        for e in _load_agent_log(project_id):
            csid = e.get('claude_session_id', '')
            if csid and csid not in log_by_csid:
                log_by_csid[csid] = e
    except Exception:
        pass
    sigs = []
    for c in convos:
        csid = c.get('session_id', '') or ''
        ask = ' '.join((c.get('first_user') or '').split())
        last = ' '.join((c.get('last_user') or '').split())
        turns = c.get('turns', 0) or 0
        if not ask and not last:
            continue
        if turns < 2 and len(ask) < 12:        # trivial "ok" / stray fragments
            continue
        summary = (log_by_csid.get(csid, {}) or {}).get('summary', '') or ''
        # A scheduled/steward run's turn-1 text is a boilerplate operating
        # prompt — near-identical across every such session. As a clustering
        # seed it is actively harmful: it collapses unrelated work into one
        # "Autonomous agents" bucket purely because the sessions START the same
        # way. Observed 2026-08-06: an entire load-time investigation was filed
        # there, because that work was appended to a transcript whose first
        # message was `[Steward cycle] …` (the same first-message-wins problem
        # that mislabelled the conversation list). The chat's real subject is in
        # the completion summary and in what the user actually typed.
        if _AUTOMATION_PROMPT_RE.match(ask):
            ask = summary or last or ask[:120]
        ts = ''
        try:
            if c.get('mtime'):
                ts = datetime.fromtimestamp(c['mtime'], tz=timezone.utc).isoformat()
        except Exception:
            ts = ''
        sigs.append({
            'csid': csid,
            'ask': ask[:220],
            'summary': summary[:220],
            'turns': turns,
            # display label carried into the topic cache so the UI never has to
            # resolve a csid against its (limited) loaded conversation list.
            'label': (ask or last or '(chat)')[:90],
            'ts': ts,
        })
    return sigs


_INSTRUCTION = (
    "You review a software project's chat history and produce a concise TOPIC "
    "digest for the project owner. Input (stdin) is a JSON array of chats, each "
    "with: id (a short handle like \"c3\"), ask (the opening request), summary "
    "(a one-line recap if any), turns (message count).\n\n"
    "Cluster the chats into DISTINCT TOPICS — a subject / feature / issue / "
    "effort. A subject discussed across several chats MUST become ONE topic; "
    "merge aggressively and never emit two topics for the same subject. Collapse "
    "routine autonomous or scheduled maintenance runs (night-shift, cost-review, "
    "soak-checks, watchers, steward cycles) into a SINGLE topic titled "
    "\"Autonomous agents\" with status \"automated\".\n\n"
    "For each topic output:\n"
    "- title: 2-6 words, specific (e.g. \"In-app browser pane\", not \"UI work\")\n"
    "- gist: ONE sentence on the current state / what it is about\n"
    "- status: \"open\" (active or unresolved), \"resolved\" (looks done), or "
    "\"automated\" (recurring background work)\n"
    "- chat_ids: array of the id handles (e.g. [\"c1\",\"c7\"]) of the chats in "
    "this topic. EVERY input chat must appear in exactly one topic — copy the "
    "id values verbatim.\n\n"
    "Return ONLY a JSON object {\"topics\": [ ... ]} — no markdown, no prose. "
    "Order by importance: unresolved/active first, automated last. Aim for 6-15 "
    "topics."
)


def _synthesize(sigs):
    # Hand the model SHORT ids (c0, c1, …) not the 36-char session UUIDs — LLMs
    # mangle long ids, which silently zeroed every topic's chat list. Map back.
    idmap = {}
    meta = {}          # csid -> {label, ts} for the UI (no client-side lookup needed)
    payload = []
    for i, s in enumerate(sigs):
        sid = f'c{i}'
        idmap[sid] = s['csid']
        meta[s['csid']] = {'label': s.get('label', ''), 'ts': s.get('ts', '')}
        payload.append({'id': sid, 'ask': s['ask'], 'summary': s['summary'], 'turns': s['turns']})
    raw = _scribe_call(_MODEL, _INSTRUCTION, json.dumps(payload, ensure_ascii=False))
    txt = (raw or '').strip()
    m = re.search(r'\{.*\}', txt, re.S)       # tolerate ```json fences / stray prose
    if m:
        txt = m.group(0)
    data = json.loads(txt)
    topics = data.get('topics', []) if isinstance(data, dict) else []
    out, seen = [], set()
    for t in topics:
        title = str(t.get('title', '')).strip()
        if not title:
            continue
        slug = _slug(title)
        if slug in seen:
            continue
        seen.add(slug)
        status = t.get('status', 'open')
        if status not in ('open', 'resolved', 'automated'):
            status = 'open'
        ids = t.get('chat_ids') or t.get('chat_csids') or []
        csids = [idmap[x] for x in ids if x in idmap]
        out.append({
            'id': slug,
            'title': title[:80],
            'gist': str(t.get('gist', '')).strip()[:280],
            'status': status,
            'chat_csids': csids,
            'chat_count': len(csids),
            'chats': [{'csid': c, 'label': meta.get(c, {}).get('label', ''),
                       'ts': meta.get(c, {}).get('ts', '')} for c in csids],
        })
    return out


def _overlay_state(project_id, topics):
    state = _load_json(_state_path(project_id), {})
    for t in topics:
        t['user_state'] = (state.get(t['id']) or {}).get('state', 'open')
    return topics


def _staleness(project_id, cache):
    """Has anything been said since this digest was built?

    `stale` used to mean only "no cache exists", so ANY cache reported itself
    fresh — a digest generated 2026-07-28 was still answering `stale: false` on
    2026-08-06 with 177 chats it had never seen. That is fine for a side panel
    and disqualifying for a primary navigation surface: the user would be
    steering by an out-of-date map with nothing saying so.

    Cheap by construction — the transcript scan behind `_recent_transcripts` is
    cached per (path, mtime, size), so this is a stat sweep, not a re-parse.
    Best-effort: any failure reports not-stale rather than breaking the panel.
    Returns (stale, reason, chat_count_now).
    """
    gen = cache.get('generated_at') or ''
    try:
        p = _load_project(project_id) or {}
        convos = _recent_transcripts(p.get('project_path', ''), limit=50) or []
        # Same trivial-noise bar the synthesizer applies, so the counts compare
        # like with like (this is also what keeps auth-probe "ok" fragments from
        # ever registering as a change).
        live = [c for c in convos
                if (c.get('turns', 0) or 0) >= 2
                or len(' '.join((c.get('first_user') or '').split())) >= 12]
        n_now = len(live)
        n_then = cache.get('chat_count')
        # Only SETTLED chats count as change. A conversation you are currently
        # in has its transcript touched on every turn, so without this the
        # digest reports "out of date" for the entire duration of any active
        # chat — a banner that is always on is a banner you stop reading. The
        # in-progress chat is re-clustered when it ends, which is precisely
        # when auto-refresh fires.
        settle = float(_cfg('topics_settle_seconds', 180))
        cutoff = _time.time() - settle
        settled = [c for c in live if (c.get('mtime', 0) or 0) <= cutoff]
        newest = max((c.get('mtime', 0) or 0) for c in settled) if settled else 0
        gen_ts = 0.0
        if gen:
            try:
                gen_ts = datetime.fromisoformat(gen).timestamp()
            except Exception:
                gen_ts = 0.0
        if gen_ts and newest > gen_ts:
            return True, 'chats have changed since this digest was built', n_now
        if isinstance(n_then, int) and n_now != n_then:
            return True, f'{n_now} chats now, {n_then} when built', n_now
        return False, '', n_now
    except Exception:
        return False, '', cache.get('chat_count')


# ── Auto-refresh: follow the chats, not a clock ──────────────────────────────
#
# The digest had exactly one writer — a button. So it aged silently: this
# install's was nine days and 177 chats out of date while the UI called it
# fresh. A nightly job would fix the staleness and still be wrong: it refreshes
# when nothing has happened, and doesn't when a busy afternoon has.
#
# The trigger is SESSION END, alongside Scribe / Distiller / Beacon in
# `_write_session_memory`. That is the moment a chat actually changed, it is
# already the established place for expensive best-effort per-project work, and
# it costs nothing on an idle project. The coordination loop was the other
# candidate and is the wrong one: it only acts on projects with >=2 live agents,
# so a single-agent project would never refresh.
#
# Every gate below exists to keep this from becoming a Haiku call per turn.
_last_auto_refresh: dict = {}      # pid -> monotonic ts of last auto refresh
_auto_lock = threading.Lock()


def _cfg(key, default):
    try:
        from mc import state as _state
        return _state.CONFIG.get(key, default)
    except Exception:
        return default


def _publish_refresh_event(project_id, n_topics):
    """Announce on the coordination event log + SSE, so a refreshed digest
    reaches the same stream as every other cross-agent signal instead of being
    a silent file write. Best-effort by construction: coordination may be
    disabled or unwired, and that must not matter here."""
    try:
        from mc.blueprints import coordination_routes as _coord
        ev = {'kind': 'TOPICS_REFRESHED', 'project_id': project_id,
              'topics': n_topics,
              'ts': datetime.now(timezone.utc).isoformat(),
              'source': 'auto:session_end'}
        _coord._append_event(project_id, ev)
        _coord._push_sse(project_id, ev)
    except Exception as e:
        _log(f"[topics] event publish skipped: {e}")


def _maybe_refresh(project_id):
    """Re-synthesize the digest iff it is genuinely out of date. Never raises."""
    try:
        if not _cfg('topics_auto_refresh_enabled', True):
            return
        cache = _load_json(_topics_path(project_id), None)
        # No digest = the user has never opened Topics for this project. Do NOT
        # build one unbidden: that would be a model call per project on the
        # first session after an update, for a surface they may never use. The
        # "Build it" button is the opt-in; auto-refresh only maintains.
        if not cache:
            return
        stale, reason, _ = _staleness(project_id, cache)
        if not stale:
            return
        # Debounce per project. A burst of short sessions is one refresh, not
        # five. Mirrors the Distiller's cross-project walk debounce.
        interval = float(_cfg('topics_refresh_min_interval_seconds', 900))
        now = _time.monotonic()
        with _auto_lock:
            last = _last_auto_refresh.get(project_id, 0.0)
            if last and (now - last) < interval:
                return
            _last_auto_refresh[project_id] = now
        # _lock is the same mutex the manual refresh route takes, so a click
        # and a session end can't synthesize over each other.
        with _lock:
            sigs = _gather_signals(project_id)
            if not sigs:
                return
            topics = _synthesize(sigs)
            _atomic_write(_topics_path(project_id), {
                'topics': topics, 'chat_count': len(sigs),
                'generated_at': datetime.now(timezone.utc).isoformat()})
        _log(f"[topics] auto-refreshed {project_id}: {len(topics)} topics "
             f"from {len(sigs)} chats ({reason})")
        _publish_refresh_event(project_id, len(topics))
    except Exception as e:
        # Same posture as Scribe/Distiller/Beacon: a failed digest must never
        # affect the session that triggered it.
        _log(f"[topics] auto-refresh failed for {project_id}: {e}")


def maybe_refresh_async(project_id):
    """Fire-and-forget entry point for the session-end hook.

    The worker is wrapped rather than passed directly: `_maybe_refresh` guards
    its own body, but anything raised outside that guard would surface as an
    unhandled exception on a daemon thread — noise in the log at best, and on
    some runtimes a warning that looks like a real fault in the completion
    path. Nothing from a digest refresh should ever be visible there.
    """
    def _run():
        try:
            _maybe_refresh(project_id)
        except Exception as e:
            _log(f"[topics] auto-refresh worker crashed for {project_id}: {e}")

    try:
        threading.Thread(target=_run, daemon=True,
                         name=f'topics-{project_id}').start()
    except Exception as e:
        _log(f"[topics] auto-refresh dispatch failed for {project_id}: {e}")


@bp.route('/api/project/<project_id>/topics', methods=['GET'])
def get_topics(project_id):
    cache = _load_json(_topics_path(project_id), None)
    if not cache:
        return jsonify({'topics': [], 'generated_at': None, 'stale': True,
                        'stale_reason': 'no digest built yet'})
    topics = _overlay_state(project_id, cache.get('topics', []))
    stale, reason, n_now = _staleness(project_id, cache)
    return jsonify({'topics': topics, 'generated_at': cache.get('generated_at'),
                    'chat_count': cache.get('chat_count'),
                    'chat_count_now': n_now,
                    'stale': stale, 'stale_reason': reason})


@bp.route('/api/project/<project_id>/topics/refresh', methods=['POST'])
def refresh_topics(project_id):
    """Run the cheap-model synthesis now and cache it. Synchronous (the caller
    shows a spinner); best-effort — on failure returns the prior cache."""
    with _lock:
        try:
            sigs = _gather_signals(project_id)
        except Exception as e:
            return jsonify({'topics': [], 'generated_at': None,
                            'error': f'gather failed: {e}'}), 200
        if not sigs:
            return jsonify({'topics': [], 'generated_at': None, 'error': 'no chats yet'}), 200
        try:
            topics = _synthesize(sigs)
        except Exception as e:
            prev = _load_json(_topics_path(project_id), None) or {}
            return jsonify({'topics': _overlay_state(project_id, prev.get('topics', [])),
                            'generated_at': prev.get('generated_at'),
                            'error': f'synthesis failed: {e}'}), 200
        cache = {'topics': topics, 'chat_count': len(sigs),
                 'generated_at': datetime.now(timezone.utc).isoformat()}
        _atomic_write(_topics_path(project_id), cache)
        return jsonify({'topics': _overlay_state(project_id, topics),
                        'generated_at': cache['generated_at'],
                        'chat_count': len(sigs), 'stale': False})


def _open_backlog(project_id):
    p = _load_project(project_id) or {}
    return [{'id': i.get('id'), 'text': (i.get('text') or '').strip()[:200]}
            for i in (p.get('backlog') or [])
            if i.get('status') not in ('done', 'proposed') and i.get('id')
            and (i.get('text') or '').strip()]


def _done_topics(project_id):
    cache = _load_json(_topics_path(project_id), None) or {}
    state = _load_json(_state_path(project_id), {})
    out = []
    for t in cache.get('topics', []):
        if (state.get(t['id']) or {}).get('state') == 'done':
            out.append({'title': t.get('title', ''), 'gist': t.get('gist', '')})
    return out


_SWEEP_INSTRUCTION = (
    "You match COMPLETED work topics against a project's OPEN backlog. Input "
    "(stdin) is a JSON object {\"done_topics\": [{title, gist}], \"backlog\": "
    "[{id, text}]}.\n\n"
    "For each backlog item that is clearly addressed / completed by one of the "
    "done topics, output a match. Be CONSERVATIVE: only match when the item is "
    "genuinely covered by a done topic; when unsure, OMIT it. Never match an "
    "item to a topic it only loosely relates to.\n\n"
    "For each match output: id (the backlog id, copied verbatim), topic (the "
    "matching topic title), confidence (\"high\"|\"medium\"|\"low\"), reason "
    "(one short clause on why it's covered).\n\n"
    "Return ONLY {\"matches\": [ ... ]} — no markdown, no prose. Omit items with "
    "no clear match; an empty list is a valid answer."
)


def _match_backlog(done_topics, backlog):
    body = json.dumps({'done_topics': done_topics, 'backlog': backlog}, ensure_ascii=False)
    raw = _scribe_call(_MODEL, _SWEEP_INSTRUCTION, body)
    txt = (raw or '').strip()
    mm = re.search(r'\{.*\}', txt, re.S)
    if mm:
        txt = mm.group(0)
    data = json.loads(txt)
    matches = data.get('matches', []) if isinstance(data, dict) else []
    valid = {b['id']: b['text'] for b in backlog}
    out = []
    for mt in matches:
        bid = mt.get('id')
        if bid not in valid:
            continue
        conf = mt.get('confidence', 'medium')
        if conf not in ('high', 'medium', 'low'):
            conf = 'medium'
        out.append({'id': bid, 'text': valid[bid], 'topic': str(mt.get('topic', ''))[:80],
                    'confidence': conf, 'reason': str(mt.get('reason', ''))[:160]})
    return out


@bp.route('/api/project/<project_id>/topics/backlog-sweep', methods=['POST'])
def backlog_sweep(project_id):
    """PROPOSE (never close) backlog items covered by topics the user marked
    done. The caller confirms, then closes each via the existing
    PATCH /backlog/<id> {status:done}. Best-effort, cheap-model."""
    with _lock:
        done = _done_topics(project_id)
        backlog = _open_backlog(project_id)
    if not done:
        return jsonify({'matches': [], 'note': 'No topics marked done yet — mark a topic done first.'})
    if not backlog:
        return jsonify({'matches': [], 'note': 'No open backlog items.'})
    try:
        matches = _match_backlog(done, backlog)
    except Exception as e:
        return jsonify({'matches': [], 'error': f'sweep failed: {e}'}), 200
    return jsonify({'matches': matches, 'done_topics': len(done), 'open_backlog': len(backlog)})


@bp.route('/api/project/<project_id>/topics/<topic_id>/state', methods=['POST'])
def set_topic_state(project_id, topic_id):
    """Mark a topic done / archived / open (open clears it). Persists by slug so
    it survives re-synthesis."""
    data = request.get_json(silent=True) or {}
    new = data.get('state', 'open')
    if new not in ('open', 'done', 'archived'):
        return jsonify({'error': 'bad state'}), 400
    # The id goes into a filename: only a project that exists gets a state file.
    if not _load_project(project_id):
        return jsonify({'error': 'project not found'}), 404
    with _lock:
        # Read for a write: a state file that does not parse is moved aside to
        # `<name>.corrupt-<UTC stamp>` and logged first (it used to read as {}
        # and this click then saved one topic over every other mark). One that
        # could not be read, or moved, is left alone and nothing is saved.
        try:
            state = _aside.load_for_update(
                _state_path(project_id),
                log=lambda m: _log(f'[topics] {m}'), what='topic state')
        except _aside.StateFileUnreadable:
            return jsonify({'error': 'topic state was not saved'}), 500
        if new == 'open':
            state.pop(topic_id, None)
        else:
            state[topic_id] = {'state': new, 'at': datetime.now(timezone.utc).isoformat()}
        saved = _atomic_write(_state_path(project_id), state)
    if not saved:
        return jsonify({'error': 'topic state was not saved'}), 500
    return jsonify({'ok': True, 'state': new})
