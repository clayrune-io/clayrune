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

A signal is the conversation's when its `sid` (the Clayrune session id) or
its `csid` (the transcript id, stamped since 2026-12-01) is one of the
conversation's ids.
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


def _is_ours(signal, wanted) -> bool:
    return isinstance(signal, dict) and bool(
        wanted.intersection(i for i in (signal.get('sid'), signal.get('csid')) if i))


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
    have.extend(s for s in hot if s not in have)
    have = kept['cold'].setdefault(pid, [])
    have.extend(line for line in cold if line not in have)
    _atomic_write_text(dest / ARCHIVE_FILE, json.dumps(kept, indent=2, ensure_ascii=False))
    check = _load(dest)
    if any(s not in check['hot'].get(pid, []) for s in hot) or any(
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
    names both the Clayrune session (`sid`) and the transcript (`csid`), so
    it links the two when the agent-log row that did is gone. Read-only."""
    d = _distiller()
    wanted = {i for i in ids or () if i}
    out = []
    if d is None or not wanted or not d._skill_stats_path(project_id).is_file():
        return out
    with d._get_skill_stats_lock(project_id):
        signals = d._read_skill_stats(project_id).get('signals') or []
    for signal in signals:
        if _is_ours(signal, wanted):
            for i in (signal.get('sid'), signal.get('csid')):
                if isinstance(i, str) and i and i not in wanted and i not in out:
                    out.append(i)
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
                back = [s for s in hot if s not in signals]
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
