"""Guide / walkthrough / scribe-read endpoints — blueprint 1.9 (MODERNIZATION_PLAN.md).

Moved VERBATIM from server.py — FOUR source regions, 5 routes:
  • /api/guide/stream + /api/guide/ask — the "Ask Claydo" assistant, with its
    context preparation (_claydo_cwd, _claydo_recent_changelog,
    _claydo_prepare_context). Provider process details belong to AgentRuntime;
    guide_stream only translates the provider-neutral stream into SSE.
  • /api/project/<id>/scribe-stats — Scribe telemetry READ (SPEC §8). Route
    only: the Scribe/condense/checkpoint machinery (_scribe_extract,
    _write_session_memory, _commit_managed_entry, _mem_* helpers, anything
    taking _get_mem_write_lock) is dispatch/teardown family (1.12) and stays
    in server.py untouched — CLAUDE.md "Memory system" lock+atomic discipline.
  • /api/project/<id>/memory/search — read-only retrieval route (SPEC §3
    Leg B; the 1.5 splice-guard leftover). _memory_search itself STAYS in
    server.py: it is shared with the deterministic read floor in
    _build_agent_context (dispatch, 1.12) and walks the deep memory helpers
    (_get_memory_path/_get_archive_path/_mem_split) — so it arrives via wire().
  • /api/walkthrough/sample-project — first-run onboarding project creator,
    with its seed-file helpers (_clayrune_agent_rules, _clayrune_readme).
    NOT _clayrune_api_reference/_clayrune_universal_capabilities — those feed
    _build_agent_context and stay with dispatch.

Single permitted edits (the 1.7 SESSION_LABELS_PATH wired-placeholder
pattern): 5× `Path(__file__).parent` → wired `_SERVER_DIR` (in this module
__file__ would resolve to mc/blueprints/, breaking data/claydo + USER_GUIDE
+ CHANGELOG paths), and 1× `CONFIG.get` → `state.CONFIG.get` (Phase-0 live
alias, 1.7 precedent).
"""

import json
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Callable

from flask import Blueprint, Response, jsonify, request

from mc import locations
import mc.skills as _skills
import mc.agent_runtime as _agent_runtime
from mc import characters as _chars_mod
from mc import engine_selection
from mc import doc_search as _doc_search
from mc import memory_fts as _mem_fts
from mc import state
from mc.core import now_iso, _log

bp = Blueprint('guide_routes', __name__)

# ── wired by server.py (see wire()) ──────────────────────────────────────────
load_project: Callable[[str], Any] = None  # type: ignore[assignment]
save_project: Callable[..., Any] = None  # type: ignore[assignment]
DATA_DIR: Path = None  # type: ignore[assignment]
_memory_search: Callable[..., Any] = None  # type: ignore[assignment]
_SERVER_DIR: Path = None  # type: ignore[assignment]


def _guide_engine(data, project_id=None):
    """Resolve the guide/workshop engine without embedding Claude tiers."""
    project = load_project(project_id) if project_id else None
    model_override = data.get('model') if 'model' in data else None
    resolved = engine_selection.resolve_engine(
        state.CONFIG, project,
        provider_override=data.get('provider') or '',
        model_override=model_override,
        legacy_default='claude',
    )
    return resolved, str(data.get('effort') or '').strip()


def _guide_runtime_answer(resolved, effort, prompt, cwd):
    context_path = Path(cwd) / 'CLAUDE.md'
    try:
        system_prompt = context_path.read_text(encoding='utf-8') if context_path.exists() else ''
    except OSError:
        system_prompt = ''
    return _agent_runtime.run_text_transform(
        resolved.provider,
        prompt=prompt,
        system_prompt=system_prompt,
        model=resolved.model,
        effort=effort,
        cwd=cwd,
    )


def wire(*, load_project_fn, save_project_fn, data_dir, memory_search_fn,
         server_dir, **_legacy_runtime_kwargs):
    """Late-bind cross-family deps: load_project/save_project (projects
    family, 1.11), _memory_search, DATA_DIR, and the server-dir
    anchor (server.py's Path(__file__).parent — repo root in dev, app dir
    frozen). Called once from server.py at import, BEFORE
    app.register_blueprint(bp)."""
    global load_project, save_project, DATA_DIR, _memory_search
    global _SERVER_DIR
    load_project = load_project_fn
    save_project = save_project_fn
    DATA_DIR = data_dir
    _memory_search = memory_search_fn
    _SERVER_DIR = server_dir



# ── "Ask Claydo" guide assistant ────────────────────────────────────────────

# Dedicated cwd for Claydo's provider runtime. Without an explicit cwd, the
# selected CLI would inherit the server's working directory (= this project's
# project_path) and dump its session transcripts into
# `~/.claude/projects/<encoded-mc-path>/`. The startup transcript-backfill then
# scans that directory and synthesizes agent_log entries — so Claydo
# conversations would appear in MC's Agent Log tab. Routing Claydo's claude
# into a sandbox dir under data/ encodes to a path no project owns, so the
# transcripts stay isolated.
def _claydo_cwd():
    d = _SERVER_DIR / 'data' / 'claydo'
    # One-time rename of the old data/playdo/ sandbox dir from before the
    # mascot was renamed Playdo -> Claydo. The directory holds Claude's
    # CLAUDE.md (regenerated on every call) and ~/.claude transcripts keyed
    # off this cwd. Renaming preserves transcript continuity.
    if not d.exists():
        old = _SERVER_DIR / 'data' / 'playdo'
        if old.exists():
            try:
                old.rename(d)
            except Exception:
                # Cross-device rename or permission issue — fall through
                # and just create the new dir; old transcripts stay where
                # they are (not catastrophic, just lose continuity).
                pass
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def _claydo_recent_changelog(max_entries=15):
    """Extract the last N entries from CHANGELOG.md so Claydo can answer
    about features shipped after USER_GUIDE.md was last updated.

    Entries are demarcated by `## [YYYY-MM-DD...]` headers. Returns the
    concatenated tail with a section header, or empty string on failure.
    """
    try:
        import re as _re
        cl_path = _SERVER_DIR / 'CHANGELOG.md'
        if not cl_path.exists():
            return ''
        text = cl_path.read_text(encoding='utf-8')
        # Split on `## [` boundaries while preserving the marker.
        parts = _re.split(r'(?m)^## \[', text)
        # parts[0] is preamble (title + intro); rest are entries with the
        # leading `## [` stripped.
        entries = parts[1:]
        if not entries:
            return ''
        recent = entries[:max_entries]
        rebuilt = '\n'.join('## [' + e.rstrip() for e in recent)
        return '\n\n---\n\n## Recent changes (from CHANGELOG)\n\n' + rebuilt
    except Exception:
        return ''


def _claydo_prepare_context():
    """Read USER_GUIDE.md, append a recent-CHANGELOG tail, and materialize
    the result as `data/claydo/CLAUDE.md` (idempotent — only rewrites when
    content drifts). Centralizes context setup for both `/api/guide/ask`
    and `/api/guide/stream`.

    Returns (cwd, None) on success; (cwd, (error_message, http_code)) on
    failure so the caller can `return jsonify({'error': ...}), code`.
    """
    cwd = _claydo_cwd()
    guide_path = _SERVER_DIR / 'docs' / 'USER_GUIDE.md'
    if not guide_path.exists():
        return cwd, ('guide not available — docs/USER_GUIDE.md missing', 500)
    try:
        guide_text = guide_path.read_text(encoding='utf-8')
    except Exception as e:
        return cwd, (f'guide read failed: {e}', 500)
    combined = guide_text + _claydo_recent_changelog()
    try:
        guide_md = Path(cwd) / 'CLAUDE.md'
        if not guide_md.exists() or guide_md.read_text(encoding='utf-8') != combined:
            guide_md.write_text(combined, encoding='utf-8')
    except Exception:
        pass  # Non-fatal — fall through; Claude will just see less context.
    return cwd, None


# ── Builder modes (Prompt Builder Phase 1, docs/PROMPT_BUILDER_DESIGN.md) ────
# Claydo's two workshop modes reuse the ask-mode engine (no-tools claude
# subprocess + materialized CLAUDE.md) with a different brief and their own
# sandbox cwds, so each mode keeps its own transcripts and context cache.

_CLAYDO_MODES = ('ask', 'prompt', 'character')

_CLAYDO_BUILDER_BRIEFS = {
    'prompt': 'PROMPT_BUILDER_BRIEF.md',
    'character': 'CHARACTER_BUILDER_BRIEF.md',
}


def _claydo_builder_cwd(mode: str) -> str:
    """Per-mode sandbox under data/claydo/ — same transcript-isolation
    rationale as _claydo_cwd (the parent dir encodes to a path no project
    owns)."""
    d = Path(_claydo_cwd()) / f'builder-{mode}'
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def _claydo_prepare_builder_context(mode: str):
    """Materialize docs/claydo/<brief> as the builder cwd's CLAUDE.md
    (drift-checked, like _claydo_prepare_context). Same return contract."""
    cwd = _claydo_builder_cwd(mode)
    brief_path = _SERVER_DIR / 'docs' / 'claydo' / _CLAYDO_BUILDER_BRIEFS[mode]
    if not brief_path.exists():
        return cwd, (f'builder brief missing — docs/claydo/{_CLAYDO_BUILDER_BRIEFS[mode]}', 500)
    try:
        brief_text = brief_path.read_text(encoding='utf-8')
    except Exception as e:
        return cwd, (f'brief read failed: {e}', 500)
    try:
        brief_md = Path(cwd) / 'CLAUDE.md'
        if not brief_md.exists() or brief_md.read_text(encoding='utf-8') != brief_text:
            brief_md.write_text(brief_text, encoding='utf-8')
    except Exception:
        pass  # Non-fatal — Claydo just builds with less guidance.
    return cwd, None


def _claydo_project_context_block(project_id):
    """Compact, best-effort project grounding for builder modes (design §4):
    name, summary, AGENT_RULES head, installed skill names. Rides the
    per-request prompt ONLY — never the materialized CLAUDE.md, which is
    mode-global and cached across users of the modal."""
    if not project_id:
        return ''
    try:
        p = load_project(project_id)
    except Exception:
        return ''
    if not p:
        return ''
    lines = ["Context about the user's current project:",
             f"- Project: {p.get('name') or project_id}"]
    summary = (p.get('summary') or '').strip()
    if summary:
        lines.append(f'- Summary: {summary[:300]}')
    pp = p.get('project_path') or ''
    if pp:
        try:
            rules_path = Path(pp) / 'AGENT_RULES.md'
            if rules_path.is_file():
                head = rules_path.read_text(encoding='utf-8')[:1000].strip()
                if head:
                    lines.append('- Agent rules (head):\n' + head)
        except Exception:
            pass
        try:
            names = [s.get('name', '') for s in _skills.list_skills(
                project_path=pp, project_id=project_id, include_body=False)]
            names = [n for n in names if n][:15]
            if names:
                lines.append('- Installed skills: ' + ', '.join(names))
        except Exception:
            pass
    return '\n'.join(lines)[:2500]


def _claydo_existing_agents_block(project_id):
    """The agent types that already exist, for ask mode.

    Ask Claydo runs with no tools, so unlike a hired agent it cannot GET
    /api/characters itself. A team proposal has to reuse what exists before
    inventing more, so the same list the roster and the Floor read rides the
    per-request prompt (never the cached CLAUDE.md). Best-effort: '' on any
    failure, which only means Claydo proposes without reuse.
    """
    try:
        project_path = None
        if project_id:
            p = load_project(project_id)
            project_path = (p or {}).get('project_path') or None
        items = _chars_mod.list_characters(project_path=project_path,
                                           project_id=project_id)
    except Exception as e:
        _log(f'[claydo] existing-agents block skipped: {e}')
        return ''
    if not items:
        return ''
    lines = ['Existing agents on this install (reuse these in a team '
             'proposal before proposing new ones):']
    for c in items[:40]:
        eng = c.get('engine') or {}
        engine = ' / '.join(v for v in (eng.get('provider'), eng.get('model'),
                                        eng.get('effort')) if v) or 'project default engine'
        goes_by = f" (goes by {c['agent_name']})" if c.get('agent_name') else ''
        desc = str(c.get('description') or '')[:120]
        lines.append(f"- {c['scope']}:{c['name']}{goes_by} [{engine}]: {desc}")
    return '\n'.join(lines)[:3000]


@bp.route('/api/guide/stream', methods=['POST'])
def guide_stream():
    """Streaming variant of /api/guide/ask. Spawns claude with stream-json output
    and forwards text deltas to the client as Server-Sent Events.

    SSE protocol:
      data: {"type":"delta","text":"<chunk>"}\n\n
      data: {"type":"done","answer":"<full text>"}\n\n
      data: {"type":"error","message":"..."}\n\n

    The full assembled answer is emitted in the final `done` event so the
    client can run its existing marker parser on the complete text. The
    incremental `delta` events are purely for the typing-animation effect.
    """
    data = request.get_json() or {}
    question = (data.get('question') or '').strip()
    if not question:
        return jsonify({'error': 'question required'}), 400
    if len(question) > 2000:
        return jsonify({'error': 'question too long (max 2000 chars)'}), 400

    # Builder modes (Prompt Builder Phase 1): same engine, different brief
    # + sandbox. 'ask' keeps its brief and sandbox; its only addition is the
    # existing-agents list (_claydo_existing_agents_block), so a team proposal
    # reuses what the install already has.
    mode = (str(data.get('mode') or 'ask')).strip().lower()
    if mode not in _CLAYDO_MODES:
        return jsonify({'error': 'mode must be ask|prompt|character'}), 400
    project_id = (str(data.get('project_id') or '')).strip() or None

    history = data.get('history', [])
    if not isinstance(history, list):
        history = []
    # Builder interviews span more turns than help-desk Q&A — keep a
    # longer tail so round-1 answers survive to the draft.
    history = history[-12:] if mode != 'ask' else history[-6:]

    # Materialize the mode's context as CLAUDE.md in its working directory
    # so the Claude CLI auto-loads it. Avoids the Windows 32 KB
    # CreateProcess command-line limit which the 24 KB guide hit when
    # passed via `--append-system-prompt`.
    if mode == 'ask':
        cwd, err = _claydo_prepare_context()
    else:
        cwd, err = _claydo_prepare_builder_context(mode)
    if err is not None:
        return jsonify({'error': err[0]}), err[1]

    ctx_block = (_claydo_project_context_block(project_id) if mode != 'ask'
                 else _claydo_existing_agents_block(project_id))

    lines = []
    if ctx_block:
        lines.append(ctx_block)
        lines.append('')
    if history:
        lines.append('Previous exchange in this conversation:')
        for m in history:
            role = 'User' if (m.get('role') or '') == 'user' else 'You'
            text = (m.get('text') or '').strip()[:1000]
            if text:
                lines.append(f'{role}: {text}')
        lines.append('')
        lines.append(f'Current question: {question}')
    elif ctx_block:
        lines.append(f'Current question: {question}')
    full_question = '\n'.join(lines) if lines else question
    # Tail-truncate (recency wins; the ctx block is the first casualty,
    # which is the right sacrifice). stdin has no length limit either way.
    cap = 14000 if mode != 'ask' else 8000
    if len(full_question) > cap:
        full_question = full_question[-cap:]

    resolved, effort = _guide_engine(data, project_id)

    # The runtime owns provider transport, command-length handling, no-tools
    # enforcement, and process cleanup. The route owns only Claydo's SSE shape.
    def sse(payload):
        return f'data: {json.dumps(payload)}\n\n'

    def generate_runtime():
        full_text_parts = []
        try:
            context_path = Path(cwd) / 'CLAUDE.md'
            system_prompt = context_path.read_text(encoding='utf-8') if context_path.exists() else ''
            for delta in _agent_runtime.stream_text_transform(
                    resolved.provider, prompt=full_question,
                    system_prompt=system_prompt, model=resolved.model,
                    effort=effort, cwd=cwd, max_turns=2):
                if delta:
                    full_text_parts.append(delta)
                    yield sse({'type': 'delta', 'text': delta})
            yield sse({'type': 'done', 'answer': ''.join(full_text_parts).strip()})
        except _agent_runtime.CLINotInstalledError:
            yield sse({'type': 'error', 'message': 'Selected provider CLI not found on this server'})
        except TimeoutError as e:
            yield sse({'type': 'error', 'message': str(e)[:2000]})
        except Exception as e:
            yield sse({'type': 'error', 'message': str(e)[:2000]})

    return Response(generate_runtime(), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-cache',
        'X-Accel-Buffering': 'no',  # disable nginx buffering if behind a proxy
    })


@bp.route('/api/guide/ask', methods=['POST'])
def guide_ask():
    """Single-shot ask of the in-app Claydo guide assistant.

    Uses the selected provider with `docs/USER_GUIDE.md` as system prompt, runs
    the user's question (optionally with prior-turn context), returns the
    answer. No project context, no memory writes, no agent_log entry. Each
    call is fully independent — `history` is just prepended to the prompt.

    Request body: {question: str, history?: [{role: 'user'|'assistant', text: str}]}.
    The answer may contain inline `[clayrune:...]` markers — the frontend
    parses + strips them and triggers UI actions (highlight, goto, open-modal).
    """
    data = request.get_json() or {}
    question = (data.get('question') or '').strip()
    if not question:
        return jsonify({'error': 'question required'}), 400
    # Cap length to avoid a runaway prompt eating tokens.
    if len(question) > 2000:
        return jsonify({'error': 'question too long (max 2000 chars)'}), 400

    # Validate + cap conversation history (last 6 messages = ~3 exchanges).
    history = data.get('history', [])
    if not isinstance(history, list):
        history = []
    history = history[-6:]

    # See `_claydo_prepare_context`: USER_GUIDE.md + recent CHANGELOG tail
    # is materialized as CLAUDE.md in Claydo's cwd (avoids the Windows 32 KB
    # CreateProcess limit that --append-system-prompt would hit).
    cwd, err = _claydo_prepare_context()
    if err is not None:
        return jsonify({'error': err[0]}), err[1]

    # Build the user prompt: prior turns (if any) + current question.
    if history:
        lines = ['Previous exchange in this conversation:']
        for m in history:
            role = 'User' if (m.get('role') or '') == 'user' else 'You'
            text = (m.get('text') or '').strip()[:1000]
            if text:
                lines.append(f'{role}: {text}')
        lines.append('')
        lines.append(f'Current question: {question}')
        full_question = '\n'.join(lines)
    else:
        full_question = question
    # Hard cap on the assembled prompt to keep us tame.
    if len(full_question) > 8000:
        full_question = full_question[-8000:]

    resolved, effort = _guide_engine(data, data.get('project_id'))
    try:
        answer = _guide_runtime_answer(resolved, effort, full_question, cwd)
    except _agent_runtime.CLINotInstalledError:
        return jsonify({'error': 'Selected provider CLI not found on this server'}), 500
    except TimeoutError:
        return jsonify({'error': 'Claydo timed out (>60s)'}), 504
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    return jsonify({'answer': answer.strip()})
# ── Scribe telemetry (SPEC §8) ───────────────────────────────────────────────

@bp.route('/api/project/<project_id>/scribe-stats', methods=['GET'])
def get_scribe_stats(project_id):
    """Scribe-outcome counters: scribe_extracted vs scribe_fell_back:<reason>.
    Lets a silent 100%-fallback be detected before relying on scribe output."""
    fp = DATA_DIR / f'{project_id}_scribe_stats.json'
    if not fp.exists():
        return jsonify({})
    try:
        return jsonify(json.loads(fp.read_text(encoding='utf-8') or '{}'))
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ── Memory retrieval (SPEC §3 Leg B) — read-only route; _memory_search wired ─────
@bp.route('/api/project/<project_id>/memory/continuity', methods=['GET'])
def get_continuity_route(project_id):
    """What this project is part-way through, and what was promised."""
    p = load_project(project_id)
    if not p:
        return jsonify({'error': 'project not found'}), 404
    from mc import memory as _mem
    # No `owner` = the merged view, which is what a human wants: every agent's
    # working state on one screen, with `by_owner` carrying the split for a UI
    # that wants to show whose is whose.
    owner = request.args.get('owner')
    return jsonify(_mem.read_continuity(p, owner=owner) if owner is not None
                   else _mem.read_continuity(p))


@bp.route('/api/project/<project_id>/memory/continuity', methods=['PUT'])
def put_continuity_route(project_id):
    """Replace slots. Omitted slots are left alone; an empty list clears one.

    Replace-only by design: there is no append, which is what keeps the record
    a fixed size and removes the need for any eviction policy at all.
    """
    p = load_project(project_id)
    if not p:
        return jsonify({'error': 'project not found'}), 404
    d = request.get_json(silent=True) or {}
    from mc import memory as _mem
    try:
        return jsonify(_mem.write_continuity(
            p,
            threads=d.get('threads'),
            commitments=d.get('commitments'),
            understanding=d.get('understanding'),
            # Editing without naming an owner touches the shared bucket, never
            # an agent's own slots — a human correcting the record should not
            # silently overwrite what Dave is part-way through.
            owner=d.get('owner')))
    except OSError as e:
        return jsonify({'error': f'write failed: {e}'}), 500


@bp.route('/api/project/<project_id>/memory/positions', methods=['GET'])
def list_positions_route(project_id):
    """Standing positions for this project — what we decided, and why."""
    p = load_project(project_id)
    if not p:
        return jsonify({'error': 'project not found'}), 404
    from mc import memory as _mem
    return jsonify(_mem.list_positions(p))


@bp.route('/api/project/<project_id>/memory/positions', methods=['POST'])
def write_position_route(project_id):
    """Record a decision, usually a decision NOT to do something.

    Body: {subject, position, reason, expires_when?, decided?, body?, slug?}

    Capture is deliberately explicit rather than mined from transcripts. Most
    "no" in a conversation is not a decision ("no, use tabs"), so a scan would
    bury the twenty entries that matter under noise. The trigger that works is
    narrow: the agent proposed something and it was declined, or the agent
    evaluated something and recommended against it.
    """
    p = load_project(project_id)
    if not p:
        return jsonify({'error': 'project not found'}), 404
    d = request.get_json(silent=True) or {}
    from mc import memory as _mem
    try:
        fn = _mem.write_position(
            p, d.get('subject', ''), d.get('position') or d.get('verdict', ''),
            d.get('reason', ''), expires_when=d.get('expires_when', ''),
            decided=d.get('decided', ''), body=d.get('body', ''),
            slug=d.get('slug', ''), triggers=d.get('triggers', ''))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except OSError as e:
        return jsonify({'error': f'write failed: {e}'}), 500
    return jsonify({'ok': True, 'file': fn}), 201


@bp.route('/api/project/<project_id>/memory/positions/<path:filename>',
          methods=['DELETE'])
def delete_position_route(project_id, filename):
    """Forget a position. The correction surface for a ruling that was wrong.

    Notes are demoted, never deleted — a cold note costs nothing. A position is
    different in kind: it gets its own prompt block and outranks the notes
    around it on its subject, so a bad one actively misdirects every future
    turn. Reversing a still-live question is a POST instead, which supersedes
    in place and keeps the prior reasoning under `## Previously`.
    """
    p = load_project(project_id)
    if not p:
        return jsonify({'error': 'project not found'}), 404
    from mc import memory as _mem
    try:
        removed = _mem.delete_position(p, filename)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except OSError as e:
        return jsonify({'error': f'delete failed: {e}'}), 500
    if not removed:
        return jsonify({'error': 'position not found'}), 404
    return jsonify({'ok': True})


@bp.route('/api/project/<project_id>/memory/mints/<path:filename>/resolve',
          methods=['POST'])
def resolve_mint_route(project_id, filename):
    """Answer the one-word question `unresolved_mint_block` posed (MC-944
    step 7, §6.5 Condition 22 RESOLVE) — the route its own rendered text
    already names. Body: {verdict: "supersedes"|"unrelated_to", candidate}.

    `resolve_mint` does its own filename/sentinel validation (rejects path
    traversal, refuses a note that isn't currently `supersedes: unresolved`)
    under the same per-project topic write lock WRITE uses, so this route is
    a thin dispatch — no duplicate checks here.
    """
    p = load_project(project_id)
    if not p:
        return jsonify({'error': 'project not found'}), 404
    d = request.get_json(silent=True) or {}
    from mc import memory as _mem
    try:
        ok = _mem.resolve_mint(p, filename, d.get('verdict', ''),
                                candidate=d.get('candidate', ''))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    if not ok:
        return jsonify({'error': 'not found or not unresolved'}), 404
    return jsonify({'ok': True})


@bp.route('/api/project/<project_id>/memory/search', methods=['GET'])
def memory_search(project_id):
    """Ranked-grep over the project memory corpus (SPEC §3 Leg B), PLUS a cold
    tier underneath (MC-918): SQLite FTS5 over Claude Code transcripts + the
    agent log, real message excerpts rather than curated notes. The
    mc-memory-search skill wraps this; the deterministic read floor calls
    _memory_search directly at dispatch and never sees the cold tier — see
    mc/memory_fts.py's module docstring for why.

    Response stays a bare JSON array for backward compatibility (existing
    hits are passed through unmodified). Cold hits are simply APPENDED after
    the curated ones and self-identify via `tier: 'cold'` plus `session_id`/
    `timestamp` — "clearly labelled" per the brief, without changing the
    shape callers already parse.
    """
    p = load_project(project_id)
    if p is None:
        return jsonify({'error': 'not found'}), 404
    q = (request.args.get('q') or '').strip()
    if not q:
        return jsonify({'error': 'missing q'}), 400
    try:
        k = int(request.args.get('k', 3))
    except (TypeError, ValueError):
        k = 3
    # `expand` = extra notes reached by one [[wikilink]] hop off the hits; each
    # carries `via`. Defaults to 0 here (explicit search stays purely lexical);
    # the dispatch read floor opts in via read_floor_link_expand.
    try:
        expand = int(request.args.get('expand', 0))
    except (TypeError, ValueError):
        expand = 0
    hits = _memory_search(p, q, k, expand=expand)
    try:
        cold_k = int(request.args.get('cold_k', _mem_fts._cold_k_default()))
    except (TypeError, ValueError):
        cold_k = _mem_fts._cold_k_default()
    if cold_k > 0:
        try:
            hits = hits + _mem_fts.cold_search(p, q, limit=cold_k)
        except Exception as e:
            _log(f'[memory_fts] cold tier skipped: {e}')
    return jsonify(hits)


# ── Walkthrough onboarding project ────────────────────────────────────────────

# Help-desk persona seeded as AGENT_RULES.md in the Clayrune project workspace.
# `_build_agent_context()` reads AGENT_RULES.md and prepends it to the agent's
# system prompt automatically, so any session dispatched inside Clayrune
# behaves as a platform expert with the right pointers to the install's docs.
def _clayrune_agent_rules(mc_root: Path) -> str:
    # Keep this short — it ships into every first-message `--append-system-prompt`
    # CLI arg, and Windows' CreateProcess command-line limit is ~32 KB. Verbose
    # personas plus rules + activity + recent conversations easily exceed it.
    docs = mc_root / 'docs' / 'USER_GUIDE.md'
    changelog = mc_root / 'CHANGELOG.md'
    return (
        "You are the in-app help desk for Clayrune, the platform this user "
        "is running. Help them use it: explain features, "
        "walk through workflows, fix confusion. Be concise.\n"
        "\n"
        f"User guide: {docs}\n"
        f"Changelog (feature history): {changelog}\n"
        f"Source: {mc_root}\n"
        "Read the user guide for how-to questions; the changelog for "
        "\"is X supported yet?\"; source only when deeply technical.\n"
        "\n"
        "When the user asks \"show me X\", describe the click path using the "
        "UI vocabulary (\"sidebar → Hivemind → New\", \"three-dot menu → "
        "Configure GitHub\"). Don't edit the install codebase unless the user "
        "explicitly asks — you're a help desk, not a developer here.\n"
    )


def _clayrune_readme() -> str:
    return (
        "# Clayrune — your onboarding project\n"
        "\n"
        "This project is your guided tour of Clayrune. Everything here is real:\n"
        "the backlog items are things to try, and the agent attached to this\n"
        "project is set up as the in-app help desk — ask it anything about\n"
        "how the platform works.\n"
        "\n"
        "## Try this first\n"
        "Open the Agent tab and type:\n"
        "\n"
        "    show me what this app can do\n"
        "\n"
        "The agent has been briefed (see `AGENT_RULES.md`) and can read the\n"
        "full user guide + changelog of your local install.\n"
        "\n"
        "## What's in the backlog\n"
        "A short list of platform features to explore — drag-snap, tile button,\n"
        "scheduler, hivemind, skills, MCP, GitHub sync. Tick them off as you go.\n"
        "\n"
        "## You can also use this project for real work\n"
        "Nothing about this workspace is special — once you're done with the\n"
        "tour, you can repurpose it, archive it, or just delete the project\n"
        "and start fresh.\n"
    )


@bp.route('/api/walkthrough/sample-project', methods=['POST'])
def create_sample_project():
    """Create the Clayrune onboarding project. Idempotent. The URL keeps the
    legacy `sample-project` slug so older walkthrough JS keeps working; the
    actual project ID is `clayrune`. Normally a no-op backup these days:
    seed_onboarding_on_startup() already created the project on first boot
    (skipping the tour used to mean a fresh install had no project at all)."""
    created = _seed_onboarding_project()
    return jsonify({'ok': True, 'id': 'clayrune', 'existed': not created})


def seed_onboarding_on_startup():
    """First-boot seeding, called from server startup: create the Clayrune
    onboarding project once, independent of the walkthrough — it used to be
    created only by tour step 6's onEnter, so skipping (or never starting)
    the tour left a fresh install with zero projects.

    Marker-gated (data/onboarding_seeded.flag — deliberately OUTSIDE
    DATA_DIR so load_projects() never sees it): a user who deletes the
    project stays deleted; an established install (any project json already
    in DATA_DIR) just gets the marker stamped so upgrades never resurrect
    a deleted onboarding project."""
    try:
        marker = DATA_DIR.parent / 'onboarding_seeded.flag'
        if marker.exists():
            _heal_missing_onboarding_project()
            return
        if not _has_real_user_project():
            _seed_onboarding_project()
        marker.write_text(now_iso(), encoding='utf-8')
    except Exception as e:
        print(f"[onboarding] startup seed failed: {e}", flush=True)


def _heal_missing_onboarding_project():
    """One-time repair for installs damaged by the incognito-skip bug.

    The buggy seeder counted _incognito.json as an existing project, so it
    stamped the seed marker WITHOUT ever creating the Clayrune project — a
    fresh install that skipped the tour ended up permanently empty, and the
    marker blocks a normal re-seed. This runs when the seed marker is already
    set: if there is still no real user project AND no clayrune.json, seed it
    once. Guarded by its OWN one-shot marker (onboarding_heal_v1.flag), so a
    user who deliberately empties their app never sees the project resurrected
    more than this single repair pass. No-op on healthy installs."""
    heal_marker = DATA_DIR.parent / 'onboarding_heal_v1.flag'
    if heal_marker.exists():
        return
    try:
        if (not _has_real_user_project()
                and not (DATA_DIR / 'clayrune.json').exists()):
            _seed_onboarding_project()
        heal_marker.write_text(now_iso(), encoding='utf-8')
    except Exception as e:
        print(f"[onboarding] heal failed: {e}", flush=True)


def _has_real_user_project() -> bool:
    """True if DATA_DIR holds at least one REAL user project.

    Deliberately excludes (a) sidecar telemetry files by suffix and (b) the
    `_incognito` / `_steward_*` pseudo-projects that startup bootstraps just
    BEFORE us (_ensure_incognito_project runs first, writing
    data/projects/_incognito.json). A naive `any(DATA_DIR.glob('*.json'))`
    counts that incognito file and mis-classifies a fresh install as
    established, so the onboarding project never gets seeded when the tour is
    skipped. Mirrors the UI's realProjectCount filter
    (isIncognitoProject + isStewardWorkspace + isOnboardingProject).

    Also excludes the pre-2026-05-08 starter (`sample-project`), which the
    walkthrough used to create in place of `clayrune`. Installs old enough to
    carry one counted as "established", so the upgrade seeded no Clayrune
    project and the first-run tour never auto-started — the starter was
    standing in for a real project it never was.

    MC-990: also excludes the reserved Ideas workspace (`_is_ideas_workspace`)
    for the same reason — it is app infrastructure seeded at every boot, not
    evidence the user has set anything up."""
    from mc.blueprints.project_routes import EXCLUDED_SIDECAR_SUFFIXES
    for f in DATA_DIR.glob('*.json'):
        if f.name.endswith(EXCLUDED_SIDECAR_SUFFIXES):
            continue
        try:
            p = json.loads(f.read_text(encoding='utf-8'))
        except Exception:
            continue
        if not isinstance(p, dict):
            continue
        if p.get('_is_incognito_project') or p.get('_is_steward_workspace'):
            continue
        if p.get('_is_onboarding_project') or p.get('id') in ('clayrune', 'sample-project'):
            continue
        if p.get('_is_ideas_workspace'):
            continue
        return True
    return False


# ── Ideas workspace (MC-990: Brainstorm handoff) ────────────────────────────

IDEAS_WORKSPACE_ID = '_ideas'


def _seed_ideas_workspace() -> bool:
    """Create the reserved, system-owned Ideas workspace if absent. Returns
    True if created, False if it already existed.

    Leading underscore is deliberate (precedent: `_incognito`) -- every
    frontend id-slugifier in this repo (`project-forms.js` `autoSlug` and its
    duplicates) strips leading/trailing underscores from a user-typed name,
    so ordinary project creation can never collide with this id. A plain
    `'ideas'` id was tried first and rejected on review (MC-990 D1): on any
    install where the user already had a project literally named "Ideas",
    this function saw the file, returned False, and every Claydo Brainstorm
    session then landed in the user's REAL project -- its rules, its memory,
    silently. If a record still turns up at this id without the workspace
    marker (an install that predates the rename, or something else entirely),
    refuse loudly rather than silently adopting a project we don't own.

    The projectless home for a Claydo-started Brainstorm session
    (docs/BRAINSTORM_HANDOFF_SPEC.md §1). Provisioned as app infrastructure at
    boot — never by an agent, never by Brainstorm itself — so
    `/api/project/<id>/agent/dispatch` (which refuses a missing/invalid
    `project_path`) has somewhere durable to land before the user has named a
    project. A real project record with the ordinary transcript/resume/
    provider/agent-log paths: deliberately NOT `_incognito` (that pseudo-
    project forces incognito and omits the agent log + memory a durable
    exploration needs), and seeded with no AGENT_RULES.md / project memory of
    its own so no unrelated project's rules leak into an idea explored here.
    `_is_ideas_workspace` marks it so pickers can exclude it as an output
    destination — same shape `_is_onboarding_project` already gives the
    `clayrune` tour project.
    """
    pid = IDEAS_WORKSPACE_ID
    filepath = DATA_DIR / f'{pid}.json'
    if filepath.exists():
        try:
            existing = json.loads(filepath.read_text(encoding='utf-8'))
        except Exception as e:
            print(f"[ideas] existing record at reserved id \"{pid}\" is unreadable, "
                  f"refusing to touch it: {e}", flush=True)
            return False
        if not isinstance(existing, dict) or not existing.get('_is_ideas_workspace'):
            print(f"[ideas] refusing to seed -- reserved id \"{pid}\" is already a project "
                  "record without the _is_ideas_workspace marker; something else has "
                  "claimed it", flush=True)
        return False

    base = locations.projects_folder(state.CONFIG.get('auto_workspace_base'))
    workspace = base / pid
    try:
        workspace.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        print(f"[ideas] workspace folder create failed: {e}", flush=True)

    ts = now_iso()
    project = {
        'id': pid,
        'name': 'Ideas',
        '_is_ideas_workspace': True,
        'domain': 'general',
        'status': 'active',
        'project_path': str(workspace),
        'summary': "Brainstorm conversations started from Claydo before a project exists.",
        'description': (
            "System home for Brainstorm sessions started outside any project. "
            "Finish an exploration, then use its \"Use this exploration\" card "
            "to send the brief to a real project — nothing here is written "
            "anywhere else on its own."
        ),
        'last_updated': ts,
        'backlog': [],
        'activity_log': [{'ts': ts, 'msg': 'Ideas workspace created'}],
    }
    save_project(pid, project)
    return True


def seed_ideas_workspace_on_startup():
    """Boot-time seed for the Ideas workspace, called once from server.py
    startup (same one-shot-marker shape as seed_onboarding_on_startup, kept
    as its own marker: the two projects are provisioned for unrelated
    reasons and neither's presence should gate the other's re-seed)."""
    try:
        marker = DATA_DIR.parent / 'ideas_workspace_seeded.flag'
        if marker.exists():
            return
        _seed_ideas_workspace()
        marker.write_text(now_iso(), encoding='utf-8')
    except Exception as e:
        print(f"[ideas] startup seed failed: {e}", flush=True)


def _seed_onboarding_project() -> bool:
    """Create the onboarding project if absent. Returns True if created,
    False if it already existed."""
    pid = 'clayrune'
    filepath = DATA_DIR / f'{pid}.json'
    if filepath.exists():
        return False

    # Auto-assign a workspace folder so the agent can dispatch immediately.
    base = locations.projects_folder(state.CONFIG.get('auto_workspace_base'))
    workspace = base / 'clayrune'
    try:
        workspace.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        _log(f"[guide] creating onboarding workspace failed: {e}", flush=True)

    # Seed README + AGENT_RULES so the dispatched agent acts as the help desk
    # with concrete pointers to the install's docs. We only write these files
    # if they don't already exist — the user may have edited them and we
    # shouldn't trample.
    try:
        mc_root = _SERVER_DIR
        readme_path = workspace / 'README.md'
        if not readme_path.exists():
            readme_path.write_text(_clayrune_readme(), encoding='utf-8')
        rules_path = workspace / 'AGENT_RULES.md'
        if not rules_path.exists():
            rules_path.write_text(_clayrune_agent_rules(mc_root), encoding='utf-8')
    except Exception as e:
        # Seeding files is best-effort — the project still works without them,
        # the agent will just be generic instead of help-desk-themed.
        _log(f"[guide] seeding onboarding workspace files failed: {e}", flush=True)

    ts = now_iso()
    project = {
        'id': pid,
        'name': 'Clayrune',
        # Marks this as the seeded onboarding starter (not a real user project).
        # The frontend's first-run walkthrough detection excludes it from the
        # "real project count" via isOnboardingProject() so a fresh install still
        # auto-starts the tour despite the startup seed guaranteeing count >= 1.
        '_is_onboarding_project': True,
        'domain': 'general',
        'status': 'active',
        'project_path': str(workspace),
        'summary': 'Onboarding & help desk for the Clayrune platform — ask the agent anything.',
        'description': (
            "Your guided tour of Clayrune. Ask the agent in this project "
            "anything about how to use the platform — backlog, scheduler, "
            "hivemind, skills, MCP, agent modes, snap layouts, GitHub sync. "
            "Everything here is real; you can also use this project to "
            "actually run agents."
        ),
        'current_task': 'Tour Clayrune — ask the agent "show me what this app can do"',
        'next_action': 'Set up your first real project (click + on Home)',
        'last_updated': ts,
        'backlog': [
            {'id': 'cr-01', 'text': 'Tour Clayrune — ask the agent: "show me what this app can do"',
             'status': 'open', 'priority': 'high', 'created_at': ts},
            {'id': 'cr-02', 'text': 'Set up your first real project — click + on Home',
             'status': 'open', 'priority': 'normal', 'created_at': ts},
            {'id': 'cr-03', 'text': 'Drag this modal\'s title bar near the right edge — it snaps to the right half',
             'status': 'open', 'priority': 'normal', 'created_at': ts},
            {'id': 'cr-04', 'text': 'Click the grid icon in the header to tile all open modals',
             'status': 'open', 'priority': 'normal', 'created_at': ts},
            {'id': 'cr-05', 'text': 'Use the pin icon (top-right of this modal) to collapse the data sheet',
             'status': 'open', 'priority': 'normal', 'created_at': ts},
            {'id': 'cr-06', 'text': 'Connect GitHub: open a project → 3-dot menu → Configure GitHub sync',
             'status': 'open', 'priority': 'normal', 'created_at': ts},
            {'id': 'cr-07', 'text': 'Set up a recurring agent run: Scheduler in the sidebar',
             'status': 'open', 'priority': 'low', 'created_at': ts},
            {'id': 'cr-08', 'text': 'Try a Hivemind: sidebar → Hivemind → New',
             'status': 'open', 'priority': 'low', 'created_at': ts},
            {'id': 'cr-09', 'text': 'Install a skill: sidebar → Skills → Browse built-ins',
             'status': 'open', 'priority': 'normal', 'created_at': ts},
            {'id': 'cr-10', 'text': 'Configure an MCP server: sidebar → MCP',
             'status': 'open', 'priority': 'low', 'created_at': ts},
            {'id': 'cr-11', 'text': 'Toggle compact mode: Settings → Advanced features',
             'status': 'open', 'priority': 'low', 'created_at': ts},
        ],
        'activity_log': [
            {'ts': ts, 'msg': 'Clayrune onboarding project created'}
        ],
    }
    save_project(pid, project)
    return True


# ── Brainstorm handoff transfer (MC-990) ────────────────────────────────────
# docs/BRAINSTORM_HANDOFF_SPEC.md — the ONE server route that performs the
# transfer. The Exploration brief text is re-derived HERE from the real
# transcript (via agent_routes.resolve_transcript_messages, the same
# vendor-agnostic reader the Runs panel viewer uses) rather than trusted from
# the request body — the client only ever supplies identifiers (session id,
# marker ordinal, destination) and the human-edited destination/backlog
# fields, never the brief content or a filesystem path. This mirrors
# `mc:team`'s split: the model can propose structure, but content that lands
# on disk is re-read from a source of truth the model doesn't control.

EXPLORATION_READY_MARKER = '[clayrune:exploration-ready]'


def _find_exploration_brief(messages, version):
    """Return (brief_text, total_versions) for the `version`-th (1-based)
    assistant message carrying EXPLORATION_READY_MARKER, or (None, total) if
    `version` doesn't exist. `messages` is the `messages` list
    `resolve_transcript_messages` returns — vendor-agnostic role/text pairs."""
    marker_texts = [
        m.get('text') or '' for m in (messages or [])
        if m.get('role') == 'assistant' and EXPLORATION_READY_MARKER in (m.get('text') or '')
    ]
    total = len(marker_texts)
    if not isinstance(version, int) or version < 1 or version > total:
        return None, total
    raw = marker_texts[version - 1]
    # Strip the terminal marker line itself (and any trailing blank line before
    # it) — it is a rendering instruction for the chat, not part of the brief.
    brief = re.sub(r'\n?[ \t]*' + re.escape(EXPLORATION_READY_MARKER) + r'[ \t]*\Z', '', raw).strip()
    return (brief or None), total


_PROJECT_ID_RE = re.compile(r'^[a-z][a-z0-9_-]{0,63}$')
_RESERVED_PROJECT_IDS = {IDEAS_WORKSPACE_ID, '_incognito'}


def _brainstorm_transfer_key(claude_session_id, version, dest_ref):
    return f'{claude_session_id}:{version}:{dest_ref}'


# One lock per transfer_key (same dict+guard shape as media.py `_lock_for` /
# distiller.py `_get_skill_stats_lock`). MC-990 D3 (review finding): the
# idempotency check (`prior = ...`) and the write that satisfies it (the
# source save recording `_brainstorm_transfers`) are two separate operations
# with nothing atomic between them -- a double-tap, a second tab, or a retry
# during a slow save can both pass the check before either has written,
# producing two backlog items (and, in create mode, a race on the same new
# project record). Keyed by transfer_key (session+version+destination), not
# a single route-wide lock, so unrelated transfers stay concurrent; the dict
# grows unbounded over the process lifetime the same way the precedents
# above do -- acceptable given how rarely a given transfer_key recurs.
_transfer_locks: dict[str, threading.Lock] = {}
_transfer_locks_guard = threading.Lock()


def _transfer_lock_for(transfer_key: str) -> threading.Lock:
    with _transfer_locks_guard:
        if transfer_key not in _transfer_locks:
            _transfer_locks[transfer_key] = threading.Lock()
        return _transfer_locks[transfer_key]


@bp.route('/api/project/<project_id>/brainstorm/transfer', methods=['POST'])
def brainstorm_transfer(project_id):
    """Transfer one Brainstorm Exploration brief into a project as a durable
    doc + one open backlog item. See module docstring above and
    docs/BRAINSTORM_HANDOFF_SPEC.md."""
    from mc.blueprints.agent_routes import resolve_transcript_messages
    from mc.blueprints.workflow_routes import _is_agent_caller
    from mc.blueprints.secrets_routes import _require_human_passcode
    from mc.blueprints.project_routes import (
        _refuse_project_path_in_install_dir, _ensure_backlog_numbers, _format_backlog_key,
    )

    if _is_agent_caller():
        return jsonify({
            'error': ('the Brainstorm handoff is human-only -- no agent session may '
                      'transfer an exploration into a project on its own (CLAUDE.md '
                      'authority guard, MC-990). Use the Clayrune UI review form.'),
        }), 403

    body = request.get_json(silent=True) or {}
    # MC-995: Origin check alone is forgeable — also require the retyped
    # dashboard passcode, same gate as every other human-only mutation.
    refusal = _require_human_passcode(body)
    if refusal is not None:
        return refusal
    p_source = load_project(project_id)
    if p_source is None:
        return jsonify({'error': 'source project not found'}), 404

    claude_session_id = str(body.get('claude_session_id') or '').strip()
    if not claude_session_id:
        return jsonify({'error': 'claude_session_id required'}), 400
    version = body.get('version')
    if isinstance(version, str) and version.strip().isdigit():
        version = int(version.strip())
    if not isinstance(version, int) or version < 1:
        return jsonify({'error': 'version must be a positive integer'}), 400
    provider = str(body.get('provider') or 'claude').strip().lower()

    transcript_payload, status = resolve_transcript_messages(p_source, claude_session_id, provider)
    if status != 200:
        return jsonify(transcript_payload), status
    brief_text, total_versions = _find_exploration_brief(transcript_payload.get('messages'), version)
    if brief_text is None:
        return jsonify({
            'error': (f'brief version {version} not found in this conversation '
                      f'({total_versions} version(s) present) -- it may have been '
                      'revised or the marker not yet emitted'),
        }), 409

    dest = body.get('destination') or {}
    mode = str(dest.get('mode') or '').strip()
    if mode == 'create':
        raw_id = str(dest.get('id') or dest.get('name') or '').strip().lower()
        new_id = re.sub(r'[^a-z0-9_-]+', '_', raw_id).strip('_')
        if not new_id or not _PROJECT_ID_RE.match(new_id):
            return jsonify({'error': 'a valid project id is required (letters, digits, _ or -)'}), 400
        if new_id in _RESERVED_PROJECT_IDS:
            return jsonify({'error': f'"{new_id}" is a reserved project id'}), 400
        dest_ref = f'create:{new_id}'
    elif mode == 'existing':
        dest_id = str(dest.get('project_id') or '').strip()
        if not dest_id:
            return jsonify({'error': 'destination.project_id required'}), 400
        dest_ref = f'existing:{dest_id}'
    else:
        return jsonify({'error': "destination.mode must be 'create' or 'existing'"}), 400

    transfer_key = _brainstorm_transfer_key(claude_session_id, version, dest_ref)
    lock = _transfer_lock_for(transfer_key)
    with lock:
        # Re-read: another request holding this SAME lock may have just
        # finished (or rolled back) an identical transfer while we were
        # waiting -- the p_source loaded above, before the lock, can be stale.
        p_source = load_project(project_id) or p_source
        prior = (p_source.get('_brainstorm_transfers') or {}).get(transfer_key)
        if prior:
            return jsonify({'ok': True, 'idempotent': True, **prior}), 200

        created_project = False
        doc_path = None
        created_folder = None  # workspace folder THIS request auto-created (mode=='create', no caller-supplied folder)
        dest_item_id = None    # backlog item inserted into an already-existing destination (mode=='existing')
        if mode == 'create':
            dest_id = None  # set once creation succeeds, below
        try:
            if mode == 'create':
                filepath = DATA_DIR / f'{new_id}.json'
                if filepath.exists():
                    return jsonify({'error': f'project id "{new_id}" already exists'}), 409
                name = str(dest.get('name') or '').strip() or new_id
                domain = str(dest.get('domain') or 'general').strip() or 'general'
                folder = str(dest.get('folder') or '').strip()
                description = str(dest.get('description') or '').strip()
                if not folder:
                    base = locations.projects_folder(state.CONFIG.get('auto_workspace_base'))
                    base.mkdir(parents=True, exist_ok=True)
                    candidate = base / new_id
                    n = 1
                    while candidate.exists():
                        candidate = base / f'{new_id}_{n}'
                        n += 1
                    candidate.mkdir(parents=True, exist_ok=True)
                    folder = str(candidate)
                    created_folder = candidate
                refusal = _refuse_project_path_in_install_dir(folder, None)
                if refusal:
                    return refusal
                try:
                    Path(folder).mkdir(parents=True, exist_ok=True)
                except Exception as e:
                    return jsonify({'error': f'could not create workspace folder: {e}'}), 500
                ts = now_iso()
                save_project(new_id, {
                    'id': new_id, 'name': name, 'domain': domain, 'status': 'active',
                    'project_path': folder, 'description': description,
                    'last_updated': ts, 'backlog': [],
                    'activity_log': [{'ts': ts, 'msg': f'Created from Brainstorm exploration ({claude_session_id} v{version})'}],
                })
                created_project = True
                dest_id = new_id
            else:
                p_dest_check = load_project(dest_id)
                if p_dest_check is None:
                    return jsonify({'error': 'destination project not found'}), 404
                if p_dest_check.get('_is_ideas_workspace') or p_dest_check.get('_is_incognito_project'):
                    return jsonify({'error': 'cannot transfer into a reserved workspace'}), 400

            p_dest = load_project(dest_id)
            if p_dest is None:
                raise RuntimeError(f'destination project "{dest_id}" vanished mid-transfer')

            doc_rel = f'docs/brainstorm/{claude_session_id}-v{version}.md'
            doc_path = Path(p_dest.get('project_path') or '') / doc_rel
            doc_path.parent.mkdir(parents=True, exist_ok=True)
            doc_content = (
                f"# Exploration brief -- v{version}\n\n"
                f"Source: project `{project_id}`, Brainstorm conversation `{claude_session_id}`.\n\n"
                "---\n\n"
                f"{brief_text}\n"
            )
            doc_path.write_text(doc_content, encoding='utf-8')

            backlog_text = str(body.get('backlog_text') or '').strip()
            if not backlog_text:
                backlog_text = f'Run the next experiment from Brainstorm exploration v{version} (see {doc_rel})'
            backlog = p_dest.setdefault('backlog', [])
            _ensure_backlog_numbers(p_dest)
            seq = int(p_dest.get('backlog_seq') or 0) + 1
            p_dest['backlog_seq'] = seq
            item = {
                'id': str(uuid.uuid4())[:8],
                'num': seq,
                'key': _format_backlog_key(p_dest.get('backlog_key'), seq),
                'text': backlog_text,
                'priority': 'normal',
                'status': 'open',
                'created_at': now_iso(),
                'done_at': None,
                'source': 'brainstorm-handoff',
                'attachments': [],
                'links': [
                    {'type': 'brainstorm-doc', 'path': doc_rel},
                    {'type': 'brainstorm-source', 'project_id': project_id,
                     'claude_session_id': claude_session_id, 'version': version},
                ],
            }
            backlog.insert(0, item)
            p_dest['last_updated'] = now_iso()
            save_project(dest_id, p_dest)
            if not created_project:
                # Only track for rollback when the destination predates this
                # request -- a failure after this point must not leave the item
                # behind for a retry to duplicate (MC-990 D2). A newly-created
                # destination doesn't need this: deleting its whole project file
                # below removes the item along with it.
                dest_item_id = item['id']

            transfer_record = {'destination_project_id': dest_id, 'doc_path': doc_rel, 'backlog_item_id': item['id']}
            p_source = load_project(project_id) or p_source
            transfers = p_source.setdefault('_brainstorm_transfers', {})
            transfers[transfer_key] = transfer_record
            save_project(project_id, p_source)

            return jsonify({'ok': True, 'idempotent': False, **transfer_record}), 201
        except Exception as e:
            _log(f'[brainstorm-transfer] failed, rolling back: {e}', flush=True)
            try:
                if doc_path is not None and doc_path.exists():
                    doc_path.unlink()
            except Exception as e2:
                _log(f'[brainstorm-transfer] rollback doc cleanup failed: {e2}', flush=True)
            try:
                if dest_item_id and dest_id:
                    p_dest_rb = load_project(dest_id)
                    if p_dest_rb is not None:
                        p_dest_rb['backlog'] = [b for b in (p_dest_rb.get('backlog') or [])
                                                if b.get('id') != dest_item_id]
                        save_project(dest_id, p_dest_rb)
            except Exception as e2:
                _log(f'[brainstorm-transfer] rollback backlog-item cleanup failed: {e2}', flush=True)
            try:
                if created_project and dest_id:
                    (DATA_DIR / f'{dest_id}.json').unlink(missing_ok=True)
            except Exception as e2:
                _log(f'[brainstorm-transfer] rollback project cleanup failed: {e2}', flush=True)
            try:
                if created_folder is not None and created_folder.exists() and not any(created_folder.iterdir()):
                    created_folder.rmdir()
            except Exception as e2:
                _log(f'[brainstorm-transfer] rollback folder cleanup failed: {e2}', flush=True)
            return jsonify({'error': f'transfer failed: {e}'}), 500


@bp.route('/api/project/<project_id>/docs/search', methods=['GET'])
def docs_search(project_id):
    """Ranked BM25 search over the project's `docs/` tree (MC-950).

    Reads the project's own `project_path` (resolved to the main checkout when
    that is a worktree), so gitignored design docs and `_journal/` entries are
    found even by an agent whose worktree cannot see them. `_journal/` hits
    carry `tier: 'journal'` and rank lower. `score` is positive,
    higher-is-better, and NOT a relevance probability: a query with no answer
    still returns scored hits, so read the snippet. See mc/doc_search.py.
    """
    p = load_project(project_id)
    if p is None:
        return jsonify({'error': 'not found'}), 404
    q = (request.args.get('q') or '').strip()
    if not q:
        return jsonify({'error': 'missing q'}), 400
    try:
        limit = int(request.args.get('limit', 5))
    except (TypeError, ValueError):
        limit = 5
    return jsonify(_doc_search.search(p, q, limit))
