"""Approve all: one passcode for the posts a person was shown in the confirm.

The caller sends the list it displayed. Each entry is approved only while its
text, account and time are still the displayed ones, and goes through the same
`desk_tick.approve_and_send` as a single Approve, so every approval and
publish-time check applies to each one. Nothing outside the list is touched.
"""
from __future__ import annotations

from flask import jsonify, request

from mc import desk_pieces as _pieces
from mc import desk_tick as _tick
from mc.core import _log

MAX_ITEMS = 50
_REQUIRED = ('piece_id', 'version_id', 'body_sha', 'account_id')
# Approved and then did not go out. `held` has already lost the stamp.
_NOT_SENT = ('held', 'failed', 'unknown_outcome')


def clean_items(raw: object) -> list[dict]:
    """The whole list is checked before any of it is approved."""
    if not isinstance(raw, list) or not raw:
        raise _pieces.PieceError('items must be a list of the posts you are approving')
    if len(raw) > MAX_ITEMS:
        raise _pieces.PieceError(f'at most {MAX_ITEMS} posts can be approved at once')
    for item in raw:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) and item[k] for k in _REQUIRED):
            raise _pieces.PieceError('each item needs piece_id, version_id, body_sha and account_id')
        if not isinstance(item.get('scheduled_at'), (str, type(None))):
            raise _pieces.PieceError('scheduled_at must be text or null')
    return raw


def _approve_one(item: dict) -> dict:
    out = {'piece_id': item['piece_id'], 'version_id': item['version_id']}
    shown = {'body_sha': item['body_sha'], 'account_id': item['account_id']}
    if 'scheduled_at' in item:      # a time removed after the list was built would post at once
        shown['scheduled_at'] = item['scheduled_at'] or None
    try:
        piece = _tick.approve_and_send(item['piece_id'], item['version_id'], shown=shown)
    except _pieces.PieceError as e:
        changed = e.code == _pieces.CODE_CHANGED_SINCE_SHOWN
        return {**out, 'result': 'changed' if changed else 'refused', 'reason': str(e)}
    except Exception as e:
        # One broken post must not hide what happened to the ones already approved.
        _log(f"[desk_review_queue] approving {item['version_id']} failed: {e}", level='error')
        return {**out, 'result': 'refused', 'reason': 'this post could not be approved: open it and check it'}
    ver = next((v for v in piece['versions'] if v['id'] == item['version_id']), {})
    if ver.get('state') in _NOT_SENT:
        reason = (ver.get('failure') or {}).get('reason') or f"it is {ver.get('state')}"
        return {**out, 'result': 'refused', 'reason': reason, 'state': ver.get('state')}
    return {**out, 'result': 'approved', 'state': ver.get('state')}


def approve_all(items: object) -> dict:
    return {'results': [_approve_one(i) for i in clean_items(items)]}


def register(bp, human_only) -> None:
    @bp.route('/api/desk/review/approve-all', methods=['POST'])
    def approve_all_reviewed():
        data = request.get_json(silent=True)
        data = data if isinstance(data, dict) else {}
        refused = human_only('approve', data, 'a version')      # before any lookup
        if refused:
            return refused
        try:
            return jsonify(approve_all(data.get('items')))
        except _pieces.PieceError as e:
            return jsonify({'error': str(e)}), e.status
