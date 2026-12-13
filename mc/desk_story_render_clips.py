"""Desk Studio: the clips of a storyboard's newest render, for the agent to look at.

A render (`desk_engines` store, `renders`) keeps one generated clip per scene it
made (`children` -> the job's `outputs`), the clips it reused from the render
before (`base_scenes`), and, once joined, the whole video (`outputs`). Every one of
those files is written into the material library (`<library>/video/Generated/`),
so each is named here by its library path and resolved through
`desk_storyboard_media.resolve_asset`: a path that left the library, or a file
that is gone, is left out.

ONLY the newest render of this owner is used (a board re-rendered ten times does
not put ten renders in front of the agent), and at most `MAX_LISTED` rows. Which of
them are cut into frames is `desk_story_media.turn_media`'s call, under its clip cap.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from mc import desk_storyboard as _sb
from mc import desk_storyboard_media as _media
from mc.core import _log

MAX_LISTED = 10


def _store() -> dict:
    from mc import desk_engines
    with desk_engines._lock:
        return desk_engines._read_store()


def _clip_path(out: Any) -> Optional[Path]:
    rel = out.get('path') if isinstance(out, dict) else None
    try:
        return _media.resolve_asset(rel, 'video') if isinstance(rel, str) else None
    except _sb.PieceError:
        return None


def newest(kind: str, oid: str, sent_scenes: list[Any]) -> list[dict]:
    """The newest render's clips as `{title, file: Path, scene: number | None, whole: bool}`:
    the joined video when it is a file of its own, then each scene's clip in the
    render's scene order (`scene` is the number of that scene among the ones the
    page sent, matched by id). [] when there is no render, or none of its files resolve."""
    try:
        store = _store()
    except Exception as e:  # no engine store yet, or it cannot be read: the turn goes on without clips
        _log(f'[desk] storyboard render clips unavailable: {e}', flush=True)
        return []
    owner = {'kind': kind, 'id': oid}
    mine = [r for r in (store.get('renders') or {}).values() if isinstance(r, dict) and r.get('owner') == owner]
    if not mine:
        return []
    rec = max(mine, key=lambda r: r.get('created_at') or '')
    jobs = store.get('jobs') or {}
    numbers = {raw.get('id'): i + 1 for i, raw in enumerate(sent_scenes)
               if isinstance(raw, dict) and isinstance(raw.get('id'), str)}
    labels = {s.get('id'): s.get('label') or '' for s in rec.get('scene_order') or [] if isinstance(s, dict)}
    per_scene: list[tuple[Optional[str], Any]] = []
    for child in rec.get('children') or []:
        if isinstance(child, dict):
            for out in (jobs.get(child.get('job_id')) or {}).get('outputs') or []:
                per_scene.append((child.get('scene_id'), out))
    for base in rec.get('base_scenes') or []:
        if isinstance(base, dict):
            for out in base.get('outputs') or []:
                per_scene.append((base.get('scene_id'), out))
    order = [s.get('id') for s in rec.get('scene_order') or [] if isinstance(s, dict)]
    per_scene.sort(key=lambda p: order.index(p[0]) if p[0] in order else len(order))
    rows: list[dict] = []
    seen: set[Path] = set()
    for sid, out in per_scene:
        real = _clip_path(out)
        if real is None or real in seen:
            continue
        seen.add(real)
        label = labels.get(sid) or ''
        rows.append({'title': f'{label} ({real.name})' if label else real.name, 'file': real,
                     'scene': numbers.get(sid), 'whole': False})
    whole: list[dict] = []
    for out in rec.get('outputs') or []:
        real = _clip_path(out)
        if real is not None and real not in seen:
            seen.add(real)
            whole.append({'title': f'the whole rendered video ({real.name})', 'file': real, 'scene': None, 'whole': True})
    if len(rows) == 1 and not whole:
        rows[0]['whole'] = True   # a one-clip render: that clip IS the video
    return (whole + rows)[:MAX_LISTED]
