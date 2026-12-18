#!/usr/bin/env python3
"""Publish Claude Code status-line rate limits from one JSON payload on stdin."""

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def build_document(data: object) -> dict:
    if not isinstance(data, dict):
        raise ValueError('expected a JSON object')
    observed_at = datetime.now(timezone.utc)
    published = {}
    windows = data.get('rate_limits')
    if isinstance(windows, dict):
        for kind in ('five_hour', 'seven_day'):
            window = windows.get(kind)
            if not isinstance(window, dict):
                continue
            percent = window.get('used_percentage')
            reset = window.get('resets_at')
            if (type(percent) in (float, int) and 0 <= percent <= 100
                    and type(reset) in (float, int) and observed_at.timestamp() < reset < 10**11):
                published[kind] = {'used_percentage': percent, 'resets_at': reset}
    return {'source': 'claude_statusline', 'sampled_at': observed_at.isoformat(),
            'rate_limits': published}


def write_atomic(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.usage-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump(doc, fh)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path, help='usage document path')
    args = parser.parse_args(argv)
    try:
        write_atomic(args.out, build_document(json.load(sys.stdin)))
    except (OSError, ValueError) as exc:
        print(f'usage-runner: could not publish status line ({type(exc).__name__})',
              file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
