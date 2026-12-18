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

WHAT THE LIMIT IS, AND HOW FAR THAT IS KNOWN. The CLI is a compiled binary:
its warning text is in it, the number is not readable. So the limit was
measured from the index states the CLI cut or loaded whole in real sessions,
matched to nightly snapshots that hold the raw bytes:

  * UNIT: characters, not bytes. In the 2026-12-12 state the part the CLI
    KEPT was 25,209 bytes, more than any limit that prints as "24.4KB".
  * CARRIAGE RETURNS COUNT. That file was 24,965 characters without its CRs
    and 25,114 with them; the CLI called it "24.5KB" (25,114 / 1024) and cut
    it. A 2026-10-30 state kept 24,989 characters, so a limit that ignored
    CRs would have loaded the 24,965 whole.
  * VALUE: between 24,989 (the most characters ever kept) and 25,036 (the
    most that prints as "24.4KB"). 25,000 is the round number in that range
    and the likely constant. It is not proven, so the rule uses 24,989.

Leading and trailing blank space is not counted (the kept text never carries
it). Length is in UTF-16 units, the length a JavaScript string reports; no
index measured held a character where that differs from a code point, so it
is the cautious reading, not a measured one.

ONE NOTICE PER CROSSING. The finding's hashes go through `memory_health`'s
raise-once state: entering the margin mails once, going over the cut mails
once more, coming back under the cut but still inside the margin does not,
and a finding that cleared re-arms.

IT ONLY READS. The fix (shorten lines over 200 bytes, or move a line's detail
into its note) is a person's edit of a file every prompt loads.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import delivery_review as _review  # noqa: E402  (the one definition of a finding hash)

# The range the measurement allows for the CLI's limit, in characters.
CLI_CUT_RANGE = (24_989, 25_036)
# The value the rule alarms on: the low end, so an index the rule calls
# "under the cut" is under it whichever value in the range is the real one.
CLI_CUT_CHARS = CLI_CUT_RANGE[0]
# Start telling someone this many characters before the cut. One index line
# is at most 200 bytes, so the margin is a little more than one new line.
ALARM_MARGIN_CHARS = 256
# Only the native index is loaded by the CLI. The fallback index
# (`<project id>.md`) is read by the server, which does not cut it.
CLI_INDEX_NAME = 'MEMORY.md'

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
    room = CLI_CUT_CHARS - chars
    size = f'{chars:,} characters'
    if room > ALARM_MARGIN_CHARS:
        return {'label': LABEL, 'finding': None,
                'status': f'{size}, {room:,} under the cut -> ok'}
    crs = measured.get('carriage_returns') or 0
    low, high = CLI_CUT_RANGE
    facts = [
        f'- Index: {size} in {measured.get("lines", 0)} lines'
        + (f', {crs} of them carriage returns' if crs else '') + '.',
        f'- The CLI cuts at {low:,} to {high:,} characters (it prints "24.4KB"); '
        f'this check uses {low:,}.',
        '- It counts characters of the raw file, carriage returns included, not bytes.',
    ]
    fix = ['', 'Fix by hand: shorten lines over 200 bytes, or move a line\'s detail '
           'into its note.',
           'Nothing was changed. Lines the server adds are already refused at '
           'its own budget.']
    if room < 0:
        subject = f'memory index is {-room:,} characters over the CLI cut'
        status = f'{size}, {-room:,} OVER the cut -> FINDING'
        head = [f'The always-loaded memory index is {-room:,} characters over the '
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
