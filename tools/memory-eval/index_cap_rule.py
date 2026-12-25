#!/usr/bin/env python3
"""Rule (e) of the weekly memory health check: the always-loaded index against
the size at which the Claude CLI cuts it (MC-892 U0).

    python tools/memory-eval/index_cap_rule.py     # prints the one status line
    python tools/memory-eval/eval.py --notify      # the weekly run; mails once

WHY THIS FILE EXISTS (2026-12-18). `index_byte_budget` is a spend the server
chose and enforces on its own writers. The CLI has a second limit of its own:
it loads the part of MEMORY.md before that limit, drops whole lines after it,
and tells only the agent ("WARNING: MEMORY.md is 24.5KB (limit: 24.4KB) ...
1 of 150 lines were cut off"). 771 sessions from 2026-08-01 to 2026-12-18
started with the end of the index missing. Writers that go round the guarded
append (a hand edit, the CLI's own memory tool) are how the file got there,
and nothing reported it to a person.

WHAT THE LIMIT IS. The CLI is a compiled binary: its warning text is in it,
the number is not readable. It was first bounded from real sessions matched
to nightly snapshots (between 24,989 and 25,036 characters), and then
measured directly on 2026-12-24 (MC-1134, docs/MEMORY_INDEX_OWNER_SPEC.md
2.3) by running the CLI against indexes of known sizes:

  * 25,000 characters, not bytes: 25,000 load whole and 25,001 lose their
    last line. A character is a UTF-16 unit, the length a JavaScript string
    reports. Carriage returns count. Blank space at both ends does not.
  * 200 lines: line 201 is dropped however short the file is.

Both numbers live in `mc/memory_index_fit.py`, which also repairs a cut
index at the next managed memory write. This rule takes them from there so
the weekly check and the repair cannot disagree about what "cut" means.

ONE NOTICE PER CROSSING. The finding's hashes go through `memory_health`'s
raise-once state: entering the margin mails once, going over the cut mails
once more, coming back under the cut but still inside the margin does not,
and a finding that cleared re-arms.

IT ONLY READS. The repair is `mc/memory_index_fit.py`'s, at a managed memory
write, when `index_cli_fit` is `repair`.
"""
import os
import sys
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
_ROOT = os.path.dirname(os.path.dirname(_HERE))
if _ROOT not in sys.path:
    sys.path.insert(1, _ROOT)
import delivery_review as _review  # noqa: E402  (the one definition of a finding hash)
from mc import memory_index_fit as _fit  # noqa: E402  (the one definition of the cut)

# What the CLI loads, measured (see the module docstring).
CLI_CUT_CHARS = _fit.CLI_CUT_CHARS
CLI_CUT_LINES = _fit.CLI_CUT_LINES
# Start telling someone this many characters before the cut. One index line
# is at most 200 bytes, so the margin is a little more than one new line.
ALARM_MARGIN_CHARS = 256
# Only the native index is loaded by the CLI. The fallback index
# (`<project id>.md`) is read by the server, which does not cut it.
CLI_INDEX_NAME = _fit.CLI_INDEX_NAME

LABEL = '(e) index against the CLI cut'


def count_chars(text):
    """Characters as the CLI counts them: UTF-16 units of the text with
    surrounding blank space removed. Carriage returns inside it count."""
    return len((text or '').strip().encode('utf-16-le', 'surrogatepass')) // 2


def measure(mem_path):
    """-> {'chars', 'bytes', 'carriage_returns', 'lines', 'path'} for the index
    at `mem_path`, or {'skip': reason} when there is nothing the CLI would
    cut. The file is read as bytes: a text-mode read drops the carriage
    returns this count depends on. Never raises."""
    mem_path = Path(mem_path)
    if mem_path.name != CLI_INDEX_NAME:
        return {'skip': f'{mem_path.name} is not an index the CLI loads'}
    if not mem_path.exists():
        return {'skip': 'no index file'}
    try:
        raw = mem_path.read_bytes()
    except Exception as e:
        print(f'[index_cap_rule] could not read {mem_path.name}: {e}', file=sys.stderr)
        return {'skip': f'index unreadable ({type(e).__name__})'}
    text = raw.decode('utf-8', 'replace').strip()
    return {'chars': count_chars(text), 'bytes': len(text.encode('utf-8')),
            'carriage_returns': text.count('\r'),
            'lines': text.count('\n') + 1 if text else 0, 'path': str(mem_path)}


def _hash(kind):
    return _review.finding(kind, 'memory index', '', '')['hash']


def rule_index_cap(measured):
    """(e) `measured` is `measure()`'s result. -> {'label', 'status',
    'finding'}, the shape every rule in `memory_health` returns."""
    if not measured or 'skip' in measured:
        why = (measured or {}).get('skip', 'no measurement')
        return {'label': LABEL, 'finding': None, 'status': f'NOT MEASURED - {why}'}
    chars = measured['chars']
    lines = measured.get('lines') or 0
    room = CLI_CUT_CHARS - chars
    extra_lines = lines - CLI_CUT_LINES
    size = f'{chars:,} characters'
    if room > ALARM_MARGIN_CHARS and extra_lines <= 0:
        return {'label': LABEL, 'finding': None,
                'status': f'{size}, {room:,} under the cut -> ok'}
    crs = measured.get('carriage_returns') or 0
    facts = [
        f'- Index: {size} in {lines} lines'
        + (f', {crs} of them carriage returns' if crs else '') + '.',
        f'- The CLI loads the first {CLI_CUT_LINES} lines or {CLI_CUT_CHARS:,} '
        f'characters (measured on CLI {_fit.CLI_VERSION_MEASURED}).',
        '- It counts characters of the raw file, carriage returns included, not bytes.',
    ]
    fix = ['', 'With index_cli_fit set to repair (off by default) the next memory '
           'write shortens long lines, then moves the cut lines to a note beside '
           'the index. By hand: shorten lines over 200 bytes, or move a line\'s '
           'detail into its note.',
           'This check changed nothing.']
    if room < 0 or extra_lines > 0:
        by = (f'{-room:,} characters' if room < 0
              else f'{extra_lines} line' + ('' if extra_lines == 1 else 's'))
        subject = f'memory index is {by} over the CLI cut'
        status = (f'{size}, {-room:,} OVER the cut -> FINDING' if room < 0
                  else f'{lines} lines, {extra_lines} OVER the cut -> FINDING')
        head = [f'The always-loaded memory index is {by} over the '
                'size the CLI loads. The lines at its end are missing from every '
                'new Claude session.', '']
        hashes = [_hash('index-over-cli-cut'), _hash('index-near-cli-cut')]
    else:
        subject = f'memory index is within {room:,} characters of the CLI cut'
        status = f'{size}, {room:,} under the cut (margin {ALARM_MARGIN_CHARS}) -> FINDING'
        head = [f'The always-loaded memory index is {room:,} characters under the '
                'size the CLI loads. One or two more lines and the CLI starts '
                'dropping the lines at its end.', '']
        hashes = [_hash('index-near-cli-cut')]
    return {'label': LABEL, 'status': status,
            'finding': {'rule': 'e', 'hashes': hashes, 'subject': subject,
                        'body': '\n'.join(head + facts + fix) + '\n'}}


def main():
    import argparse
    import _harness
    ap = argparse.ArgumentParser(
        description='Print the index-against-the-CLI-cut status line. Reads only.')
    ap.add_argument('--project-path', default=None,
                    help="canonical project checkout (default: this repo's own "
                         'root); needed when run from an agent worktree')
    args = ap.parse_args()
    m, project = _harness.wire(project_path=args.project_path)
    try:
        rule = rule_index_cap(measure(m._get_memory_path(project)))
        print(f'{rule["label"]}: {rule["status"]}')
        print('Reports only. Mail goes out from the weekly run: '
              'python tools/memory-eval/eval.py --notify')
    finally:
        _harness.cleanup()
        _harness.assert_no_server()
    return 0


if __name__ == '__main__':
    sys.exit(main())
