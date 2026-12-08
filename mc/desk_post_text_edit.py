"""Validate one transient text proposal against the current Desk message."""
from __future__ import annotations

from typing import Any, TypedDict

from mc.core import _log
from mc.desk_pieces import MAX_BODY
from mc import desk_post_fill


class PostTextEdit(TypedDict):
    field: str
    value: str


INSTRUCTION = f"""
The reply object may also have one "edit" key. Include an edit only when the
user's newest message asks you to write or rewrite the post identified by
that message's place. Use {{"field": "text", "value": "<full replacement>"}}.
The value is plain text up to {MAX_BODY} characters. Supply no target or
other fields. When proposing an edit, set "suggest" to null and keep "reply"
short without repeating the replacement. The edit fills an unsaved draft that
the user reviews and saves. Otherwise omit "edit".
""" + desk_post_fill.INSTRUCTION


def _drop(reason: str) -> None:
    _log(f'[desk] dropped post text edit: {reason}', flush=True)


def reply_object(pairs: list[tuple[str, Any]]) -> dict:
    """Keep the first edit if the model repeats the key in a JSON object."""
    result: dict = {}
    for key, value in pairs:
        if key == 'edit' and key in result:
            _drop('second edit in the same reply')
            continue
        if key in ('field', 'value') and key in result:
            result['_duplicate_edit_field'] = True
        result[key] = value
    return result


def validate(data: dict, post_title: str | None) -> PostTextEdit | None:
    if 'edit' not in data:
        return None
    raw = data['edit']
    if post_title is None:
        _drop('the message place does not name a post')
    elif (set(data) - {'reply', 'suggest', 'edit'} or not isinstance(raw, dict)
          or set(raw) != {'field', 'value'} or not isinstance(raw['field'], str)):
        _drop('expected only a field and its value')
    elif not isinstance(value := raw['value'], str):
        _drop('the value must be a string')
    else:
        try:
            length = len(value.encode('utf-16-le')) // 2  # textarea maxlength
        except UnicodeEncodeError:
            _drop('the value contains invalid Unicode')
            return None
        field = raw['field']
        if field == 'text':
            if length <= MAX_BODY:
                return {'field': field, 'value': value}
            _drop(f'the value exceeds {MAX_BODY} characters')
        elif (fill := desk_post_fill.normalize(field, value)) is not None:
            return {'field': field, 'value': fill}
        else:
            _drop('unknown or invalid post suggestion')
    return None


def summary(post_title: str) -> str:
    title = ' '.join(post_title.splitlines()).strip() or 'this post'
    return f'Proposed new text for {title}'
