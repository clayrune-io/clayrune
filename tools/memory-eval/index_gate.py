#!/usr/bin/env python3
"""The index delivery gate, as a weekly REPORT (MC-892 U2). It moves nothing.

    python tools/memory-eval/index_gate.py                 # report + verdict file
    python tools/memory-eval/index_gate.py --no-write      # report only
    python tools/memory-eval/index_gate.py --project-path <checkout>   # from a worktree

For every bullet of the always-loaded index it answers: on the real messages
of the last 90 days where this line was needed, did the production search
deliver something that carries its knowledge? The rules are
`mc/memory_index_gate.py`; this file collects the evidence for them:

  1. REAL MESSAGES. Every user message in this checkout's Claude transcripts
     from the last 90 days: the first message of a session (a dispatch) and
     each message typed into a live one. Injected text is stripped and exact
     repeats are removed.
  2. THE REPLAY. Each message that shares distinctive tokens with a line is
     run through `mc.memory._memory_search`, the function production calls,
     at the depth production uses (the read floor's at dispatch, the per-turn
     refresh's on a live turn), with `record=None` so the replay does not
     count as a delivery. It runs against a frozen copy of the corpus, so
     every search of one run sees the same notes.
  3. THE LIVE COUNTERS (`delivery_stats.json`): when a carrier last reached a
     real prompt. The replay runs on today's corpus and is an upper bound;
     the counters are what happened.

WHAT IT WRITES. One file, `index_gate_verdicts.json`, beside the notes (JSON,
so it is not a retrieval unit, and not under `data/projects/`). It is inert:
nothing reads it in this unit. Nothing else is written. No index line is
removed, moved or stamped, no note is edited, no mail is sent.

SPEED. The plan's hand run took 628 s for 816 searches in one process. The
searches are independent, so they are spread over worker processes; each
calls the same function on the same frozen corpus and the results are put
back in message order. Transcript reading is spread the same way.

TWO READINGS OF "DELIVERED ON A LIVE TURN". The plan counts every hit the
per-turn search returns (12 + 2 linked). `mc.memory_turn` puts only the first
6 of those, plus positions, into the prompt. The verdict uses the plan's
reading; the report prints the narrower one beside it.

NEVER import `server` here (the tunnel reaper) - see `_harness.py`.
"""
import argparse
import atexit
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402
import _harness  # noqa: E402

VERDICT_FILE = 'index_gate_verdicts.json'
STATS_FILE = 'delivery_stats.json'      # mc.memory_delivery.STATS_FILE (a test pins it)
SECTIONS_KEY = 'index_evictable_sections'
# A message shorter than this is "yes" or "go on", and one longer is cut here:
# production ranks on the message as typed, but a pasted log past this point
# is not what the person asked.
MESSAGE_MIN_CHARS = 25
MESSAGE_MAX_CHARS = 2000
SEARCH_BATCH = 8


def _gate():
    root = str(_harness.repo_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    import mc.memory_index_gate as gate
    return gate


# ── 1. real messages ────────────────────────────────────────────────────────

def read_transcript(path, cutoff_day):
    """-> [(kind, day, text)] for one transcript: its user messages, cleaned.
    The first is a 'dispatch', the rest are 'turn's. Tool results, sidechains
    and meta records are not messages. A message dated before `cutoff_day`
    (a resumed old session) is left out. Returns [] and says why on a file
    that cannot be read."""
    gate = _gate()
    out, first = [], True
    try:
        file_day = time.strftime('%Y-%m-%d', time.localtime(os.path.getmtime(path)))
        with open(path, encoding='utf-8', errors='replace') as fh:
            for line in fh:
                if '"role":"user"' not in line or '"tool_result"' in line[:4000]:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict) or rec.get('isSidechain') or rec.get('isMeta'):
                    continue
                msg = rec.get('message')
                if not isinstance(msg, dict) or msg.get('role') != 'user':
                    continue
                content = msg.get('content')
                if isinstance(content, str):
                    blocks = [content]
                elif isinstance(content, list):
                    if any(isinstance(b, dict) and b.get('type') == 'tool_result'
                           for b in content):
                        continue
                    blocks = [b.get('text', '') for b in content
                              if isinstance(b, dict) and b.get('type') == 'text']
                else:
                    continue
                text = gate.clean_message('\n\n'.join(blocks))
                if len(text) < MESSAGE_MIN_CHARS:
                    continue
                kind = 'dispatch' if first else 'turn'
                first = False
                day = str(rec.get('timestamp') or '')[:10] or file_day
                if day < cutoff_day:
                    continue
                out.append((kind, day, text[:MESSAGE_MAX_CHARS]))
    except OSError as e:
        print(f'[index_gate] transcript skipped ({os.path.basename(path)}): {e}',
              file=sys.stderr)
    return out


def _read_many(args):
    paths, cutoff_day = args
    return [read_transcript(p, cutoff_day) for p in paths]


def collect_messages(files, cutoff_day, pool=None):
    """-> [{'kind', 'day', 'text'}], exact repeats removed, in transcript
    order (oldest file first) whatever the number of workers."""
    gate = _gate()
    files = sorted(files, key=lambda f: (os.path.getmtime(f), f))
    if pool is None:
        per_file = [read_transcript(f, cutoff_day) for f in files]
    else:
        chunks = [files[i:i + 40] for i in range(0, len(files), 40)]
        per_file = [rows for part in pool.map(_read_many, [(c, cutoff_day) for c in chunks])
                    for rows in part]
    seen, out = set(), []
    for rows in per_file:
        for kind, day, text in rows:
            key = gate.message_key(text)
            if key in seen:
                continue
            seen.add(key)
            out.append({'kind': kind, 'day': day, 'text': text})
    return out


# ── 2. the replay ───────────────────────────────────────────────────────────

_WORKER = {}


def _worker_init(project_path, corpus_dir, config):
    m, project = _harness.wire(corpus_snapshot=corpus_dir, project_path=project_path)
    from mc import state
    state.CONFIG.update(config)
    _WORKER.update(m=m, project=project)
    atexit.register(_harness.cleanup)


def _slim(hits):
    return [{'uid': h.get('uid'), 'file': h.get('file'), 'cls': h.get('cls')}
            for h in hits or ()]


def _worker_search(batch):
    m, project = _WORKER['m'], _WORKER['project']
    return [_slim(m._memory_search(project, text, depth, expand=expand, record=None,
                                   keep_internal=True))
            for text, depth, expand in batch]


def inline_search(m, project):
    def search(items):
        return [_slim(m._memory_search(project, text, depth, expand=expand, record=None,
                                       keep_internal=True))
                for text, depth, expand in items]
    return search


def pooled_search(pool):
    def search(items):
        batches = [items[i:i + SEARCH_BATCH] for i in range(0, len(items), SEARCH_BATCH)]
        return [hits for part in pool.map(_worker_search, batches) for hits in part]
    return search


# ── 3. the live counters ────────────────────────────────────────────────────

def read_counters(mem_dir):
    """-> (counters dict, '') or ({}, why not). Read here, not through
    `mc.memory_delivery.read_stats`, because that one reads an unreadable
    file as empty and the gate has to tell the two apart."""
    path = Path(mem_dir) / STATS_FILE
    if not path.is_file():
        return {}, f'{STATS_FILE} does not exist'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except Exception as e:
        print(f'[index_gate] {STATS_FILE} unreadable: {e}', file=sys.stderr)
        return {}, f'{STATS_FILE} unreadable ({type(e).__name__})'
    if not isinstance(data, dict) or not isinstance(data.get('units'), dict):
        return {}, f'{STATS_FILE} has no unit counters'
    return data, ''


# ── the run ─────────────────────────────────────────────────────────────────

def run_gate(m, project, messages, *, now, sections, counters, counters_error='',
             topk=6, expand=2, search=None):
    """Apply the gate to the index of `project`. -> the result dict `render`
    and `verdict_file` read. Reads the index and the corpus; writes nothing."""
    gate = _gate()
    search = search or inline_search(m, project)
    mem_path = m._get_memory_path(project)
    index_text = mem_path.read_bytes().decode('utf-8', 'replace')
    units = m._mem_corpus(mem_path.parent, mem_path.name, m._get_archive_path(project).name)
    df = gate.document_frequency(units)
    lines = gate.parse_lines(index_text)
    line_tokens = [gate.distinctive(m._mem_tokens(gate.visible_text(ln.text)), df, len(units))
                   for ln in lines]
    carriers = gate.find_carriers(lines, line_tokens, units, link_key=m._mem_link_key)

    texts = [e['text'] for e in messages]
    need = gate.need_events(lines, line_tokens, texts,
                            [set(m._mem_tokens(t)) for t in texts])
    asked = sorted({mi for rows in need.values() for mi, _k in rows})
    turn_depth = max(topk * 2, topk + 4)        # mc.memory_turn._refresh_for_turn
    replay_error, by_depth, in_prompt = '', {}, {}
    t0 = time.time()
    try:
        results = search([(texts[mi], topk if messages[mi]['kind'] == 'dispatch'
                           else turn_depth, expand) for mi in asked])
        for mi, hits in zip(asked, results):
            by_depth[mi] = gate.delivered_keys(hits)
            in_prompt[mi] = gate.delivered_keys(
                hits if messages[mi]['kind'] == 'dispatch'
                else gate.kept_on_a_turn(hits, topk))
    except Exception as e:
        replay_error = f'{type(e).__name__}: {e}'
        print(f'[index_gate] replay failed, every line stays: {replay_error}',
              file=sys.stderr)
    replay_seconds = time.time() - t0

    ev = gate.Evidence(now=now, n_messages=len(messages),
                       counters_since=(counters or {}).get('since'),
                       counters_error=counters_error, replay_error=replay_error,
                       sections=list(sections) if sections else None)
    unit_counters = (counters or {}).get('units') or {}
    rows = []
    for li, line in enumerate(lines):
        events = need.get(li, [])
        strict = [mi for mi, k in events if k >= gate.STRICT_SHARED]
        loose = [mi for mi, _k in events]
        mine = carriers[li]

        def hit(which, source):
            return sum(1 for mi in which if source.get(mi, set()) & mine)
        lasts = [str((unit_counters.get(c) or {}).get('last') or '') for c in mine]
        facts = gate.LineFacts(
            heading=line.heading, carriers=mine,
            need_strict=len(strict), hit_strict=hit(strict, by_depth),
            need_loose=len(loose), hit_loose=hit(loose, by_depth),
            last_delivery=max(lasts) if any(lasts) else None)
        verdict, reasons = gate.judge(facts, ev)
        rows.append({'line': line, 'facts': facts, 'verdict': verdict, 'reasons': reasons,
                     'prompt_strict': hit(strict, in_prompt),
                     'prompt_loose': hit(loose, in_prompt)})
    return {'rows': rows, 'evidence': ev, 'problems': gate.evidence_problems(ev),
            'n_units': len(units), 'distinctive_limit': gate.distinctive_limit(len(units)),
            'searches': len(asked), 'replay_seconds': replay_seconds,
            'topk': topk, 'expand': expand, 'turn_depth': turn_depth,
            'index_bytes': len(index_text.encode('utf-8')),
            'kinds': {k: sum(1 for e in messages if e['kind'] == k)
                      for k in ('dispatch', 'turn')}}


def _total(rows):
    return f'{len(rows)} lines, {sum(r["line"].size for r in rows):,} B'


def render(res):
    """The report, as text. Line TOPICS are not printed (the index is the
    operator's); a line is named by its number and section."""
    gate = _gate()
    rows, ev = res['rows'], res['evidence']
    out = ['INDEX DELIVERY GATE (reports only: no line was removed, moved or stamped)',
           f'  index            : {len(rows)} bullet lines, {res["index_bytes"]:,} B',
           f'  corpus           : {res["n_units"]:,} units; a token is distinctive in at '
           f'most {res["distinctive_limit"]} of them',
           f'  real messages    : {ev.n_messages:,} unique in {gate.WINDOW_DAYS} days '
           f'({res["kinds"]["dispatch"]:,} dispatch, {res["kinds"]["turn"]:,} live turns)',
           f'  replay           : {res["searches"]:,} searches in {res["replay_seconds"]:.0f} s '
           f'at depth {res["topk"]}+{res["expand"]} (dispatch), '
           f'{res["turn_depth"]}+{res["expand"]} (live turn)',
           f'  live counters    : since {str(ev.counters_since or "?")[:10]}'
           + (f' ({ev.counters_error})' if ev.counters_error else ''),
           f'  evictable list   : {", ".join(ev.sections) if ev.sections else "(none configured)"}']
    if res['problems']:
        out.append('  EVERY LINE STAYS THIS RUN: ' + '; '.join(res['problems']))
    passed = [r for r in rows if r['verdict'] == gate.PASS]
    out += ['', f'  VERDICT (the full rule): PASS {_total(passed)}; '
                f'STAY {_total([r for r in rows if r["verdict"] != gate.PASS])}']
    for r in passed:
        f = r['facts']
        out.append(f'     line {r["line"].number} [{r["line"].heading[:30]}] '
                   f'{r["line"].size} B: strict {f.hit_strict}/{f.need_strict}, '
                   f'loose {f.hit_loose}/{f.need_loose}')
    out += ['', '  WHY LINES STAY (a line can have several reasons)']
    count = {}
    for r in rows:
        for why in r['reasons']:
            count[why] = count.get(why, 0) + 1
    for why, n in sorted(count.items(), key=lambda kv: -kv[1]):
        out.append(f'     {n:>4}  {why}')

    out += ['', '  RULES 1 TO 3 ALONE (for comparison with the plan, section 5)',
            '   loose cut-off (2 shared tokens):']
    for cls in ('pass', 'delivered on under 80%', 'fewer than 5 need events', 'no carrier'):
        out.append(f'     {cls:<26}: {_total([r for r in rows if gate.loose_class(r["facts"]) == cls])}')
    loose = [r for r in rows if gate.passes_cutoff(r['facts'], strict=False)]
    strict = [r for r in rows if gate.passes_cutoff(r['facts'], strict=True)]
    both = [r for r in loose if r in strict]
    either = loose + [r for r in strict if r not in loose]
    movable = [r for r in both if not gate.always_resident(r['line'].heading)]
    dated = [r for r in rows if r['line'].date]
    out += [f'   pass, loose cut-off        : {_total(loose)}',
            f'   pass, strict cut-off       : {_total(strict)}',
            f'   pass under either          : {_total(either)}',
            f'   pass under both (rule 3)   : {_total(both)}',
            f'   ... outside feedback/gotchas: {_total(movable)}',
            f'   dated lines passing both   : {_total([r for r in both if r in dated])} '
            f'of {len(dated)}']
    for label, sel in (('loose', loose), ('strict', strict)):
        out.append(f'   {label} pass lines: ' + ', '.join(
            f'{r["line"].number} ({r["facts"].hit_loose}/{r["facts"].need_loose}; '
            f'strict {r["facts"].hit_strict}/{r["facts"].need_strict})' for r in sel))

    def prompt_ok(r, strict_cut):
        need = r['facts'].need_strict if strict_cut else r['facts'].need_loose
        got = r['prompt_strict'] if strict_cut else r['prompt_loose']
        return (bool(r['facts'].carriers) and need >= gate.MIN_NEED_EVENTS
                and got * gate.PASS_RATE[1] >= need * gate.PASS_RATE[0])
    narrow = [r for r in rows if prompt_ok(r, True) and prompt_ok(r, False)]
    out += ['', '  NARROWER READING (a live turn counts only what the prompt gets: '
                f'positions and the first {res["topk"]} hits)',
            f'   pass under both cut-offs   : {_total(narrow)}'
            + (' (lines ' + ', '.join(str(r["line"].number) for r in narrow) + ')'
               if narrow else '')]
    return '\n'.join(out) + '\n'


def verdict_file(res, written_at):
    """The JSON written beside the notes. One record per line, bound to the
    line's text by hash; a record says STAY unless every rule held."""
    gate = _gate()
    ev = res['evidence']
    return {
        'version': 1,
        'written_at': written_at,
        'note': ('Written by tools/memory-eval/index_gate.py. A report: nothing '
                 'reads this file to move a line.'),
        'rule': {'strict_shared': gate.STRICT_SHARED, 'loose_shared': gate.LOOSE_SHARED,
                 'min_need_events': gate.MIN_NEED_EVENTS,
                 'pass_rate': gate.PASS_RATE[0] / gate.PASS_RATE[1],
                 'window_days': gate.WINDOW_DAYS,
                 'recent_delivery_days': gate.RECENT_DELIVERY_DAYS,
                 'verdict_max_age_days': gate.VERDICT_MAX_AGE_DAYS},
        'evidence': {'messages': ev.n_messages, 'searches': res['searches'],
                     'corpus_units': res['n_units'], 'counters_since': ev.counters_since,
                     'sections': ev.sections or [], 'problems': res['problems']},
        'lines': [{'line': r['line'].number, 'hash': gate.line_hash(r['line'].text),
                   'section': r['line'].heading, 'bytes': r['line'].size,
                   'verdict': r['verdict'], 'reasons': r['reasons'],
                   'carriers': sorted(r['facts'].carriers),
                   'need_strict': r['facts'].need_strict, 'hit_strict': r['facts'].hit_strict,
                   'need_loose': r['facts'].need_loose, 'hit_loose': r['facts'].hit_loose,
                   'hit_strict_in_prompt': r['prompt_strict'],
                   'hit_loose_in_prompt': r['prompt_loose'],
                   'last_delivery': r['facts'].last_delivery}
                  for r in res['rows']],
    }


def main():
    gate = _gate()
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--project-path', default=None,
                    help="canonical project checkout (default: this repo's own "
                         'root); needed when run from an agent worktree')
    ap.add_argument('--no-write', action='store_true',
                    help='print the report, write no verdict file')
    ap.add_argument('--out', default=None,
                    help=f'write the verdict file here instead of {VERDICT_FILE} '
                         'beside the notes')
    ap.add_argument('--workers', type=int, default=0,
                    help='worker processes (default: half the CPUs, at most 12; '
                         '1 runs everything in this process)')
    args = ap.parse_args()
    started = time.time()
    checkout = (Path(args.project_path) if args.project_path
                else _checkout.default_checkout())
    m, project = _harness.wire(project_path=str(checkout))
    from mc import state
    cfg_path = checkout / 'config.json'
    config = json.loads(cfg_path.read_text(encoding='utf-8')) if cfg_path.exists() else {}
    state.CONFIG.update(config)
    live_dir = m._get_memory_path(project).parent
    if not m._get_memory_path(project).exists():
        raise SystemExit(f'no index at {m._get_memory_path(project)}. Nothing was measured.')
    counters, counters_error = read_counters(live_dir)
    # One frozen copy of the corpus for the whole run, workers included.
    m, project = _harness.wire(corpus_snapshot=str(live_dir), project_path=str(checkout))
    state.CONFIG.update(config)
    frozen_dir = m._get_memory_path(project).parent
    topk, expand = _harness.live_signature()
    sections = state.CONFIG.get(SECTIONS_KEY)
    sections = [s for s in sections if isinstance(s, str)] if isinstance(sections, list) else None

    now = datetime.now(timezone.utc)
    cutoff_day = (now - timedelta(days=gate.WINDOW_DAYS)).astimezone().strftime('%Y-%m-%d')
    cutoff_ts = time.mktime(time.strptime(cutoff_day, '%Y-%m-%d'))
    files = [f for f in _checkout.transcript_files(Path.home() / '.claude' / 'projects',
                                                   checkout)
             if os.path.getmtime(f) >= cutoff_ts]
    workers = args.workers or max(1, min(12, (os.cpu_count() or 2) // 2))
    pool = None
    try:
        if workers > 1:
            pool = ProcessPoolExecutor(max_workers=workers, initializer=_worker_init,
                                       initargs=(str(checkout), str(frozen_dir), config))
        t0 = time.time()
        messages = collect_messages(files, cutoff_day, pool)
        collect_seconds = time.time() - t0
        res = run_gate(m, project, messages, now=now, sections=sections,
                       counters=counters, counters_error=counters_error,
                       topk=topk, expand=expand,
                       search=pooled_search(pool) if pool else None)
    finally:
        if pool is not None:
            pool.shutdown()
    print(render(res))
    print(f'  transcripts      : {len(files):,} read in {collect_seconds:.0f} s; '
          f'whole run {time.time() - started:.0f} s with {workers} worker(s)')
    if args.no_write:
        print('  verdict file     : not written (--no-write)')
    else:
        from mc.core import _atomic_write_text
        out = Path(args.out) if args.out else live_dir / VERDICT_FILE
        _atomic_write_text(out, json.dumps(verdict_file(res, now.isoformat()),
                                           indent=1, ensure_ascii=False) + '\n')
        print(f'  verdict file     : {out}')
    _harness.cleanup()
    _harness.assert_no_server()
    return 0


if __name__ == '__main__':
    sys.exit(main())
