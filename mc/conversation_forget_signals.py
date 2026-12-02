"""Forget this conversation: the Distiller's stored signals of it.

The Distiller keeps every signal a session produced in
data/projects/<project>_skill_stats.json: the phrase, a summary, and for a
preference a verbatim quote of what the user said. Each later session end in
the project reads the in-window signals back and can write a new proposed
artifact from them (mc/distiller.py `_aggregate_per_project`). Moving the
artifact alone (mc/conversation_forget_artifacts.py) left the text that
rebuilds it: a forgotten chat's preference came back as a fresh proposal once
the 7-day proposal dedupe lapsed.

`purge` MOVES the conversation's signals into the forget record
(`signals.json`): out of the project's hot file, out of the cold archive
beside it (`*_skill_stats_archive.jsonl`), and out of the global store if it
holds any. `restore` puts them back on Undo. Nothing is deleted.

Both run under the Distiller's per-project stats lock, the lock its own
signal commit and artifact write take, so a Distiller run and a Forget
cannot interleave: whichever takes the lock second sees what the first did.

A signal is the conversation's when one of its own ids is one of the
conversation's ids, and on no other ground: `sid` (the Clayrune session id),
`csid` (the transcript it was read from, stamped since 2026-12-01) or `csids`
(every transcript and provider id of that session).

`csids` is how a signal stored with a `sid` only stays findable. A forget of
a conversation whose agent-log row has aged out knows transcript ids and no
session id; the row is the one place that tied the two. `stamp_ids` copies
that tie from the rows onto the signals at every server start, while the
rows are still there (mc/off_record_repair.py). A sid-only signal whose row
was gone before the first such start cannot be tied to any transcript:
`unlinked_count` says how many there are, and a row-less forget reports it
(`signals_unchecked`) instead of guessing.
"""

import json
from pathlib import Path

from mc.core import _atomic_write_text, _log

ARCHIVE_FILE = 'signals.json'


def _distiller():
    from mc import distiller
    return distiller if distiller._data_root is not None else None


def _stores(d, project_id) -> list:
    return [project_id, d._GLOBAL_SUPPRESSION_PID]


def _cold_path(d, pid) -> Path:
    hot = d._skill_stats_path(pid)
    return hot.with_name(hot.name.replace('_skill_stats.json', '_skill_stats_archive.jsonl'))


def ids_of(signal) -> list:
    """Every id a stored signal carries: session, transcript, provider."""
    if not isinstance(signal, dict):
        return []
    more = signal.get('csids')
    named = [signal.get('sid'), signal.get('csid')]
    named.extend(more if isinstance(more, (list, tuple)) else ())
    out = []
    for i in named:
        if isinstance(i, str) and i and i not in out:
            out.append(i)
    return out


def _is_ours(signal, wanted) -> bool:
    return bool(wanted.intersection(ids_of(signal)))


def _session_links(rows) -> dict:
    """{Clayrune session id: [every other id its agent-log rows name]}."""
    from mc import off_record
    links = {}
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        sid = row.get('session_id')
        if not isinstance(sid, str) or not sid:
            continue
        have = links.setdefault(sid, [])
        have.extend(i for i in off_record.ids_of(row) if i != sid and i not in have)
    return links


def stamp_ids(project_id, rows) -> int:
    """Copy onto each stored signal the transcript and provider ids its
    session's agent-log rows name (`csids`). Returns the signals changed.
    Idempotent; only ever adds an id a row puts next to the signal's `sid`.
    Hot file only: the cold archive is past the Distiller's window and is
    matched by `sid` alone."""
    d = _distiller()
    links = {sid: ids for sid, ids in _session_links(rows).items() if ids}
    if d is None or not links or not d._skill_stats_path(project_id).is_file():
        return 0
    changed = 0
    with d._get_skill_stats_lock(project_id):
        stats = d._read_skill_stats_for_update(project_id)
        for signal in stats.get('signals') or []:
            if not isinstance(signal, dict):
                continue
            have = ids_of(signal)
            new = [i for i in links.get(signal.get('sid')) or () if i not in have]
            if new:
                more = signal.get('csids')
                signal['csids'] = (list(more) if isinstance(more, (list, tuple)) else []) + new
                changed += 1
        if changed:
            d._write_skill_stats(project_id, stats)
    return changed


def unlinked_count(project_id) -> int:
    """Hot signals that carry a session id and no transcript id: nothing on
    disk says which conversation they came from."""
    d = _distiller()
    if d is None or not d._skill_stats_path(project_id).is_file():
        return 0
    with d._get_skill_stats_lock(project_id):
        signals = d._read_skill_stats(project_id).get('signals') or []
    return sum(1 for s in signals if isinstance(s, dict) and len(ids_of(s)) < 2)


def _core(signal):
    """A signal without the ids a server start stamps onto it: the same
    signal can be kept before the stamp and brought back by a restore after
    it (or the reverse), and is still one signal."""
    if not isinstance(signal, dict):
        return signal
    return {k: v for k, v in signal.items() if k != 'csids'}


def _missing(signals, have) -> list:
    """The `signals` that are not already in `have`, stamp aside."""
    cores = [_core(h) for h in have]
    out = []
    for s in signals:
        core = _core(s)
        if core not in cores:
            cores.append(core)
            out.append(s)
    return out


def _load(dest: Path) -> dict:
    """{'hot': {store: [signal]}, 'cold': {store: [raw line]}} from the record."""
    try:
        kept = json.loads((dest / ARCHIVE_FILE).read_text(encoding='utf-8'))
    except FileNotFoundError:
        kept = {}
    if not isinstance(kept, dict):
        raise ValueError(f'{ARCHIVE_FILE} is not a mapping')
    kept.setdefault('hot', {})
    kept.setdefault('cold', {})
    return kept


def _keep(dest: Path, pid, hot, cold) -> None:
    """Add what is about to leave a store to the forget record, and read it
    back: the store is only rewritten once its signals are safely kept."""
    kept = _load(dest)
    have = kept['hot'].setdefault(pid, [])
    have.extend(_missing(hot, have))
    have = kept['cold'].setdefault(pid, [])
    have.extend(line for line in cold if line not in have)
    _atomic_write_text(dest / ARCHIVE_FILE, json.dumps(kept, indent=2, ensure_ascii=False))
    check = _load(dest)
    if _missing(hot, check['hot'].get(pid, [])) or any(
            line not in check['cold'].get(pid, []) for line in cold):
        raise OSError('archive copy of the Distiller signals did not verify')


def _split_cold(path: Path, wanted) -> tuple:
    """-> (ours, others) raw lines of the cold archive. A line that does not
    parse is kept where it is."""
    ours, others = [], []
    try:
        text = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        return ours, others
    for raw in text.splitlines(keepends=True):
        try:
            signal = json.loads(raw)
        except ValueError:
            signal = None
        (ours if _is_ours(signal, wanted) else others).append(raw)
    return ours, others


def linked_ids(project_id, ids) -> list:
    """Ids the project's stored signals put next to one of `ids`: a signal
    names both the Clayrune session (`sid`) and its transcripts (`csid`,
    `csids`), so it links them when the agent-log row that did is gone.
    Read-only."""
    d = _distiller()
    wanted = {i for i in ids or () if i}
    out = []
    if d is None or not wanted or not d._skill_stats_path(project_id).is_file():
        return out
    with d._get_skill_stats_lock(project_id):
        signals = d._read_skill_stats(project_id).get('signals') or []
    for signal in signals:
        if _is_ours(signal, wanted):
            out.extend(i for i in ids_of(signal) if i not in wanted and i not in out)
    return out


def purge(project_id, ids, dest: Path) -> dict:
    """Move the conversation's signals into `dest`. -> {'signals': n in the
    hot files, 'archived': n in the cold archives}. Idempotent.

    Raises when a store cannot be read or the archive copy does not verify;
    that store is then left exactly as it was."""
    done = {'signals': 0, 'archived': 0}
    d = _distiller()
    wanted = {i for i in ids or () if i}
    if d is None or not wanted:
        return done
    for pid in _stores(d, project_id):
        changed = False
        with d._get_skill_stats_lock(pid):
            stats, signals = None, []
            if d._skill_stats_path(pid).is_file():
                stats = d._read_skill_stats(pid)
                signals = stats.get('signals') or []
            hot = [s for s in signals if _is_ours(s, wanted)]
            cold_path = _cold_path(d, pid)
            cold, others = _split_cold(cold_path, wanted)
            if not hot and not cold:
                continue
            _keep(dest, pid, hot, cold)
            if hot and stats is not None:
                stats['signals'] = [s for s in signals if not _is_ours(s, wanted)]
                d._write_skill_stats(pid, stats)
                changed = True
            if cold:
                _atomic_write_text(cold_path, ''.join(others))
            done['signals'] += len(hot)
            done['archived'] += len(cold)
        if changed and pid == project_id:
            # The recurrence summary counted those sessions (takes the lock itself).
            d._update_summary_cache(pid)
    return done


def restore(project_id, dest: Path) -> int:
    """Undo: put the kept signals back where they came from. Returns the
    count restored. A signal that is already there is left alone."""
    d = _distiller()
    if d is None:
        return 0
    try:
        kept = _load(dest)
    except (OSError, ValueError) as e:
        _log(f'[forget] kept Distiller signals unreadable in {dest}: {e}')
        return 0
    restored = 0
    for pid in sorted(set(kept['hot']) | set(kept['cold'])):
        hot, cold = kept['hot'].get(pid) or [], kept['cold'].get(pid) or []
        with d._get_skill_stats_lock(pid):
            if hot:
                stats = d._read_skill_stats_for_update(pid)
                signals = stats.setdefault('signals', [])
                back = _missing(hot, signals)
                if back:
                    signals.extend(back)
                    d._write_skill_stats(pid, stats)
                    restored += len(back)
            if cold:
                cold_path = _cold_path(d, pid)
                try:
                    have = cold_path.read_text(encoding='utf-8')
                except FileNotFoundError:
                    have = ''
                present = set(have.splitlines(keepends=True))
                back = [line for line in cold if line not in present]
                if back:
                    if have and not have.endswith('\n'):
                        have += '\n'
                    _atomic_write_text(cold_path, have + ''.join(back))
                    restored += len(back)
        if hot and pid == project_id:
            d._update_summary_cache(pid)
    return restored
