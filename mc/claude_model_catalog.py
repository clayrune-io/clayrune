"""The model list Claude Code downloads for the signed-in account.

Claude Code keeps it in <config dir>/cache/model-catalog/<account>-cc.json,
newest model first. It is the only live source for Claude ids that needs no
API key. The file belongs to the CLI and its shape can change without notice:
anything unexpected reads as "no live list" (None), never as a guess.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import List, Optional, Tuple

Models = List[Tuple[str, str]]

_cache: Tuple[Optional[Tuple[str, float, int]], Optional[Models]] = (None, None)


def catalog_dir() -> Path:
    base = os.environ.get('CLAUDE_CONFIG_DIR')
    return (Path(base) if base else Path.home() / '.claude') / 'cache' / 'model-catalog'


def read() -> Optional[Models]:
    """[(id, label), ...] newest first without deprecated models, or None."""
    global _cache
    try:
        stats = [(p.stat().st_mtime, p.stat().st_size, p)
                 for p in catalog_dir().glob('*-cc.json')]
        if not stats:
            return None
        mtime, size, path = max(stats, key=lambda s: s[0])
        key = (str(path), mtime, size)
        if _cache[0] != key:
            _cache = (key, _parse(path.read_text(encoding='utf-8')))
        return list(_cache[1]) if _cache[1] else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        from mc.core import _log
        _log(f'[claude] model catalog unreadable: {type(e).__name__}: {e}')
        return None


def _parse(text: str) -> Models:
    rows = json.loads(text)['catalog']['config']['models']
    return [(str(m['id']), str(m.get('name') or m['id'])) for m in rows
            if m.get('section') != 'deprecated' and str(m['id']).startswith('claude-')]
