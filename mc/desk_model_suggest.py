"""Suggest a video model for the ticked storyboard scenes (MC-1304).

Two free steps, each short enough for a phone connection to outlive it:
`shortlist` rules models out from their own contracts and matches the rest
against the scenes; `price_one` prices ONE of those through the render panel's
own estimate and, once every one has been asked, arranges the cards.

Nothing here generates, uploads or spends, and nothing is stored: each step
re-reads the saved board, and `basis` says whether it is still the board the
first step looked at.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from mc import desk_engines as engines
from mc import desk_higgsfield_models as higgs
from mc import desk_model_match as matching
from mc import desk_pieces
from mc.core import _log
from mc.desk_model_discovery.catalogue import discover

ENGINE_ID = higgs.ENGINE_ID
MAX_READS = 8      # contracts read per question
MAX_FINAL = 4      # models priced per question
_FIELDS = {'owner', 'scene_ids', 'aspect_ratio', 'project_id'}
_STALE = 'The scenes changed while Clayrune was checking. Press Suggest a model again.'


def _board(body: Any, extra: set[str]) -> dict:
    """The ticked scenes as saved, never as the browser describes them."""
    if not isinstance(body, dict) or set(body) - _FIELDS - extra:
        raise engines.Refused('invalid_input', 'Only the storyboard, its ticked scenes and the shape are accepted', 400)
    ratio = body.get('aspect_ratio')
    if ratio not in ('16:9', '9:16', '1:1'):
        raise engines.Refused('invalid_input', 'aspect_ratio must be 16:9, 9:16 or 1:1', 400)
    if body.get('scene_ids') is None:
        raise engines.Refused('invalid_input', 'Tick the scenes you want suggestions for', 400)
    from mc import desk_storyboard
    from mc.desk_render_scenes import selected_board
    kind, oid, _, project_id = engines._owner_scope(body.get('owner'), body)
    board = selected_board(desk_storyboard.get_storyboard(kind, oid), body.get('scene_ids'))
    scenes = board['scenes']
    if any((s.get('picture') or {}).get('kind') == 'video' for s in scenes):
        raise engines.Refused('local_clips_pending',
                              'A ticked scene is an uploaded clip, which no engine can render yet.', 409)
    if any(not engines._scene_prompt(s) for s in scenes):
        raise engines.Refused('invalid_input', 'Write what happens in every ticked scene first', 400)
    seen = [[s['id'], s.get('label') or '', s.get('line') or '', s.get('duration_sec'),
             (s.get('picture') or {}).get('path') or ''] for s in scenes]
    story = board.get('story') or ''
    basis = hashlib.sha256(json.dumps([seen, story, ratio]).encode()).hexdigest()
    return {'owner': body['owner'], 'project_id': project_id, 'ratio': ratio, 'scenes': scenes, 'basis': basis,
            'scene_ids': [s['id'] for s in scenes], 'seen': seen, 'story': story,
            'needs': matching.scene_needs(scenes, story)}


def _seconds(scene: dict) -> int:
    return max(1, int(math.ceil(float(scene.get('duration_sec') or 1))))


def _listed_refusal(model: dict, board: dict) -> str | None:
    """What the free catalogue already rules out, before any contract is read."""
    known = higgs.verdict(model['model_id'])
    if known is not None and known.state != higgs.RENDERABLE:
        return known.reason
    inputs = model.get('catalogue_inputs') or {}
    pictures = [bool(s.get('picture')) for s in board['scenes']]
    if inputs.get('picture') is False and any(pictures):
        return 'It takes no picture, and a ticked scene has one'
    if inputs.get('required_picture') is True and not all(pictures):
        return 'It needs a picture, and a ticked scene has none'
    ratios, ratio = model.get('aspect_ratios'), board['ratio']
    if known is None and ratios and ratio not in ratios and not (ratio == '1:1' and '16:9' in ratios):
        return f'It cannot do {ratio}'
    durations = model.get('durations_sec')
    if known is None and durations and max(durations) < max(map(_seconds, board['scenes'])):
        return 'A ticked scene is longer than any video it makes'
    return None


def _sound(model_id: str) -> str:
    """What the model's own settings do about sound when Clayrune sends nothing,
    which is what a render does: 'on', 'off' or 'unstated'."""
    record = higgs._record(model_id)
    result = record.get('result') if record else None
    params = result.get('parameters') if isinstance(result, dict) else None
    for p in params if isinstance(params, list) else []:
        if isinstance(p, dict) and p.get('name') in ('sound', 'audio', 'generate_audio'):
            default = p.get('default')
            if default is True or default == 'on':
                return 'on'
            if default is False or default == 'off':
                return 'off'
    return 'unstated'


def _contract_refusal(model_id: str, board: dict) -> str | None:
    for scene in board['scenes']:
        why = higgs.scene_refusal(model_id, has_picture=bool(scene.get('picture')), aspect_ratio=board['ratio'])
        if why:
            return why
    found = higgs.verdict(model_id)
    if found and max(found.durations) < max(map(_seconds, board['scenes'])):
        return 'A ticked scene is longer than any video it makes'
    if 'sound' in board['needs'] and _sound(model_id) == 'off':
        return 'Clayrune renders it without sound, and your scenes need speech or sound'
    return None


def _found(model: dict, board: dict) -> dict:
    model_id = model['model_id']
    inputs = higgs._inputs(model_id) or {}
    found = matching.match(board['needs'], model.get('vendor_description'), model.get('vendor_tags'),
                           sound=_sound(model_id), first_frame=bool(inputs.get('first_frame')))
    return {'model_id': model_id, 'label': model['label'], 'matched': found['matched'],
            'reason': matching.match_reason(found)}


def _catalogue(board: dict, unattended: bool) -> list[dict]:
    return discover(ENGINE_ID, kind='video', project_id=board['project_id'], unattended=unattended,
                    vendor_text=True)['models']


def shortlist(body: Any, *, unattended: bool = False) -> dict:
    board = _board(body, set())
    models = _catalogue(board, unattended)
    refused: dict[str, int] = {}

    def refuse(why: str) -> None:
        refused[why] = refused.get(why, 0) + 1

    candidates = []
    for index, model in enumerate(models):
        why = _listed_refusal(model, board)
        if why:
            refuse(why)
            continue
        # A first ranking from the list alone, to decide whose contracts to read.
        early = matching.match(board['needs'], model.get('vendor_description'), model.get('vendor_tags'))
        candidates.append((-len(early['matched']), index, model))

    fits, unread, checked = [], 0, 0
    for _, index, model in sorted(candidates, key=lambda c: c[:2])[:MAX_READS]:
        model_id = model['model_id']
        try:
            higgs.read_contract(model_id, project_id=board['project_id'], unattended=unattended)
        except engines.NotConnected:
            raise
        except (engines.EngineError, engines.Refused) as e:
            _log(f'[desk_model_suggest] contract read failed for {model_id}: {type(e).__name__}', flush=True)
        if higgs.verdict(model_id) is None:
            unread += 1
            continue
        checked += 1
        why = _contract_refusal(model_id, board)
        if why:
            refuse(why)
            continue
        fits.append((index, _found(model, board)))
    fits.sort(key=lambda f: (-len(f[1]['matched']), f[0]))

    # Two entries under one vendor name are one suggestion.
    finalists, names = [], set()
    for _, row in fits:
        name = row['label'].split(' (')[0]
        if name not in names and len(finalists) < MAX_FINAL:
            names.add(name)
            finalists.append(row)

    note = ''
    if not finalists:
        reasons = [why for why, _ in sorted(refused.items(), key=lambda r: (-r[1], r[0]))[:3]]
        note = 'No model that Clayrune checked can make these scenes.'
        if reasons:
            note += ' ' + '. '.join(reasons) + '.'
        if unread:
            note += f' {unread} could not be read from Higgsfield.'
    return {'engine_id': ENGINE_ID, 'basis': board['basis'], 'scenes_seen': board['seen'], 'story': board['story'],
            'needs': [matching.NEED_WORDS[n] for n in board['needs']],
            'finalists': [{'model_id': f['model_id'], 'label': f['label']} for f in finalists],
            'listed': len(models), 'checked': checked, 'unread': unread, 'note': note}


def _quote(model_id: str, board: dict, unattended: bool) -> dict:
    """The render panel's own estimate for the ticked scenes. A failure leaves
    the model unpriced; its text is not repeated."""
    row = {'model_id': model_id, 'credits': None, 'picture_pending': False, 'over_limit': False, 'longer': False}
    try:
        out = engines.estimate_render({
            'owner': board['owner'], 'engine_id': ENGINE_ID, 'model_id': model_id, 'aspect_ratio': board['ratio'],
            'project_id': board['project_id'], 'scene_ids': board['scene_ids']}, unattended=unattended)
    except engines.NotConnected:
        raise
    except (engines.Refused, engines.EngineError) as e:
        _log(f'[desk_model_suggest] no price for {model_id}: {getattr(e, "code", type(e).__name__)}', flush=True)
        return row
    estimate = out.get('estimate') or {}
    row.update(credits=estimate.get('credits'), picture_pending=bool(estimate.get('picture_pending')),
               over_limit=(out.get('refusal') or {}).get('code') == 'over_job_limit',
               longer=any(s['duration_sec'] > _seconds({'duration_sec': s['requested_sec']})
                          for s in out['plan']['scenes']))
    return row


def _earlier(rows: Any, allowed: list[str]) -> dict[str, dict]:
    """Prices the page already holds from earlier calls, kept to known fields."""
    out = {}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get('model_id') in allowed:
            credits = row.get('credits')
            if isinstance(credits, bool) or not isinstance(credits, (int, float)) \
                    or not math.isfinite(credits) or credits < 0:
                credits = None
            out[row['model_id']] = {'model_id': row['model_id'], 'credits': credits,
                                    **{k: row.get(k) is True for k in ('picture_pending', 'over_limit', 'longer')}}
    return out


def price_one(body: Any, *, unattended: bool = False) -> dict:
    board = _board(body, {'basis', 'model_id', 'model_ids', 'priced'})
    if body.get('basis') != board['basis']:
        raise engines.Refused('storyboard_changed', _STALE, 409)
    ids = body.get('model_ids')
    if not isinstance(ids, list) or not 0 < len(ids) <= MAX_FINAL \
            or any(not higgs.readable(ENGINE_ID, i) for i in ids) or len(set(ids)) != len(ids) \
            or body.get('model_id') not in ids:
        raise engines.Refused('invalid_input', 'Name the suggested models and the one to price', 400)
    listed = {m['model_id']: m for m in _catalogue(board, unattended)}
    model_id = body['model_id']
    if model_id not in listed or _contract_refusal(model_id, board):
        raise engines.Refused('storyboard_changed', _STALE, 409)
    priced = _earlier(body.get('priced'), ids)
    priced[model_id] = row = _quote(model_id, board, unattended)
    try:
        still = _board(body, {'basis', 'model_id', 'model_ids', 'priced'})['basis']
    except desk_pieces.PieceError:
        still = None
    if still != board['basis']:
        raise engines.Refused('storyboard_changed', _STALE, 409)
    out = {'basis': board['basis'], 'priced': row}
    if all(i in priced for i in ids):
        rows = [{**_found(listed[i], board), **priced[i]} for i in ids
                if i in listed and not _contract_refusal(i, board)]
        rows.sort(key=lambda r: -len(r['matched']))     # stable: ties keep the shortlist's order
        out.update(matching.arrange(rows))
    return out
