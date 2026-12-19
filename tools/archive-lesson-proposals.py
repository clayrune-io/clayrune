"""Archive the queued skill / preference proposals (learning plan step 1).

    python tools/archive-lesson-proposals.py                    # dry run
    python tools/archive-lesson-proposals.py --apply
    python tools/archive-lesson-proposals.py --restore          # dry run
    python tools/archive-lesson-proposals.py --restore --apply

Explorations are never moved and nothing is deleted. Rules: mc/distiller_archive.py.
"""
import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from mc import distiller_archive  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--apply', action='store_true', help='move files (default: count only)')
    ap.add_argument('--restore', action='store_true', help='bring archived proposals back')
    ap.add_argument('--date', help='archive folder YYYY-MM-DD (default: today; '
                                   'with --restore: every folder)')
    # The server keeps learning artifacts beside its own code, not under MC_DATA_DIR.
    ap.add_argument('--skills-root', default=str(REPO / 'data' / 'skills'))
    args = ap.parse_args(argv)

    root = Path(args.skills_root)
    source = root / ('_archive' if args.restore else '_proposed')
    if not source.is_dir():
        print(f'nothing to do: {source} does not exist')
        return 1
    run = distiller_archive.restore if args.restore else distiller_archive.archive
    res = run(root, apply=args.apply, date=args.date)

    verb = next(k for k in ('moved', 'would_move', 'restored', 'would_restore') if k in res)
    totals = res[verb]
    print(f'{"APPLIED" if args.apply else "DRY RUN, nothing moved"} on {root}')
    print(f'{verb.replace("_", " ")}: ' + ', '.join(
        f'{n} {kind}' for kind, n in totals['count'].items()))
    print(f'bytes: {totals["bytes"]:,}')
    span = totals['date_range']
    print(f'created: {span["oldest"] or "-"} .. {span["newest"] or "-"}')
    if 'explorations' in res:
        print(f'explorations untouched: {res["explorations"]}')
    print(f'left alone: {len(res["left_alone"])}')
    for rel, why in res['left_alone']:
        print(f'  {rel}: {why}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
