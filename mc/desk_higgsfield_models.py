"""Higgsfield sign-in video models resolved from the vendor's own contract (MC-1303).

`ENGINES['higgsfield_mcp']` lists a few models by hand. Every other video model the
account offers is resolved here from its `models_explore get` record: what it is,
which lengths and shapes it makes, which settings it insists on, what it needs to
be given. Nothing is decided from a model's id or name, and anything the contract
does not say plainly means "not renderable", with the reason.

The record is untrusted vendor data. Only validated identifiers and numbers from
it ever reach a message; its prose never does.

`scene_refusal` answers "can this model do this scene, and if not why" from the
cached contract, with no price call and no network.
"""
from __future__ import annotations

import math
import re
import threading
from dataclasses import dataclass, replace

from mc.core import _log

ENGINE_ID = 'higgsfield_mcp'
MAX_SECONDS = 600
PICTURE_ROLES = ('start_image', 'end_image', 'image_references', 'reference_image', 'image')
# Settings Clayrune puts on a generate call. A model that insists on any other is refused.
FILLED = frozenset({'prompt', 'duration', 'aspect_ratio', 'count', 'medias'})
RATIOS = ('1:1', '9:16', '16:9')

RENDERABLE, VIDEO_TOOL, REFUSED = 'renderable', 'video_tool', 'refused'
VIDEO_TOOL_REASON = 'Works on a video you already have'
UNREAD_REASON = 'Clayrune has not read what Higgsfield says about this model yet'
NO_CONTRACT_REASON = ('Clayrune could not read what Higgsfield says about this model, so it will not render it. '
                      'Price again to retry.')

_MODEL_ID = re.compile(r'[A-Za-z0-9_.\-]{1,200}')
_WORD = re.compile(r'[A-Za-z0-9_]{1,40}')
# The shared schema capture never waits (a second caller gets the old snapshot),
# so reads made from here queue instead of looking like "Higgsfield said nothing".
_read_lock = threading.Lock()


@dataclass(frozen=True)
class Verdict:
    state: str                           # renderable | video_tool | refused
    reason: str = ''
    durations: tuple[int, ...] = ()
    ratios: tuple[str, ...] = ()
    needs_picture: bool = False


def _refused(reason: str) -> Verdict:
    return Verdict(REFUSED, reason)


def _required(node: dict) -> bool:
    """Anything but a plain "optional" counts as required: an unreadable flag
    must not let an unfilled setting through."""
    value = node.get('required')
    return not (value is False or value == 'optional')


def _word(value: object) -> str:
    return value if isinstance(value, str) and _WORD.fullmatch(value) else 'one with no readable name'


def _seconds(value: object) -> int | None:
    if isinstance(value, str) and value.isdigit() and len(value) <= 4:
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return int(value) if value == int(value) and 0 < value <= MAX_SECONDS else None


def _bound(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value


def _durations(result: dict, params: list[dict]) -> tuple[int, ...]:
    """Every whole second the contract says a video may last, or () if it does not say."""
    named = [p for p in params if p.get('name') == 'duration']
    if len(named) > 1:
        return ()
    node = named[0] if named else {}
    options = node.get('options', result.get('durations'))
    if isinstance(options, list):
        return tuple(sorted({s for s in map(_seconds, options) if s is not None}))
    low, high = _bound(node.get('min')), _bound(node.get('max'))
    if low is None or high is None:
        return ()
    whole = _seconds(node.get('step', 1))
    if whole is None or high > MAX_SECONDS:
        return ()
    return tuple(range(max(1, math.ceil(low)), math.floor(high) + 1, whole))


def _ratios(result: dict, params: list[dict]) -> tuple[str, ...]:
    named = [p for p in params if p.get('name') == 'aspect_ratio']
    if len(named) > 1:
        return ()
    options = named[0].get('options') if named else None
    if options is None:
        options = result.get('aspect_ratios')
    if not isinstance(options, list):
        return ()
    return tuple(r for r in RATIOS if r in options)


def judge(result: object, model_id: str, inputs: dict | None) -> Verdict:
    """The vendor's record for one model -> can Clayrune render video with it.
    `inputs` is the picture contract already derived from the same record."""
    if not isinstance(result, dict) or result.get('id') != model_id:
        return _refused('Higgsfield described a different model than the one asked for')
    if result.get('output_type') != 'video':
        return _refused('This model does not make video')
    params = result.get('parameters')
    if not isinstance(params, list) or not all(isinstance(p, dict) and isinstance(p.get('name'), str)
                                               for p in params):
        return _refused('Higgsfield does not say which settings this model takes')
    medias = result.get('medias')
    if not isinstance(medias, list) or not all(isinstance(m, dict) for m in medias):
        return _refused('Higgsfield does not say what this model needs to be given')

    durations = _durations(result, params)
    needs_picture = accepts_video = False
    for slot in medias:
        roles = slot.get('roles')
        if not isinstance(roles, list) or not roles or not all(isinstance(r, str) for r in roles):
            return _refused('Higgsfield does not say what this model needs to be given')
        video = slot.get('type') == 'video' or any('video' in r for r in roles)
        accepts_video = accepts_video or video
        if 'required' not in slot or not _required(slot):
            continue
        if slot.get('type') in ('image', None) and any(r in PICTURE_ROLES for r in roles):
            needs_picture = True
        elif video:
            return Verdict(VIDEO_TOOL, VIDEO_TOOL_REASON)
        elif slot.get('type') == 'audio' or any('audio' in r for r in roles):
            return _refused('This model needs a sound file, which Clayrune does not send')
        else:
            return _refused('This model needs a file of a kind Clayrune does not send')
    # An editor or upscaler takes its length from the video it is given.
    if accepts_video and not durations:
        return Verdict(VIDEO_TOOL, VIDEO_TOOL_REASON)

    for p in params:
        if p['name'] not in FILLED and _required(p):
            return _refused(f'This model needs a setting Clayrune does not fill ({_word(p["name"])})')
    if not durations:
        return _refused('Higgsfield does not say how long this model’s videos are')
    ratios = _ratios(result, params)
    if not ratios:
        return _refused('Higgsfield does not say this model makes 16:9, 9:16 or 1:1')
    if needs_picture and not (inputs and inputs.get('picture_ready')
                              and (inputs.get('first_frame') or inputs.get('reference_images_max'))):
        return _refused('This model needs a picture, and Clayrune cannot tell how to send it one')
    return Verdict(RENDERABLE, durations=durations, ratios=ratios, needs_picture=needs_picture)


# -- the cached contract (no network) -----------------------------------------

def _record(model_id: str, *, stale_ok: bool = False) -> dict | None:
    """The cached vendor record; `stale_ok` also returns one past its 24 hours."""
    from mc import desk_engine_schemas
    from mc.desk_connect.higgsfield_mcp_catalogue import cached
    doc = desk_engine_schemas.read(ENGINE_ID)
    if not doc:
        return None
    if not (stale_ok and desk_engine_schemas.registered(ENGINE_ID)) and not cached(doc, 'video', model_id):
        return None
    models = doc.get('models')
    record = models.get(model_id) if isinstance(models, dict) else None
    return record if isinstance(record, dict) and record.get('kind') == 'video' else None


def verdict(model_id: str) -> Verdict | None:
    """The verdict from the cached contract; None = no usable contract cached."""
    record = _record(model_id)
    if record is None:
        return None
    return judge(record.get('result'), model_id, _inputs(model_id))


def _inputs(model_id: str) -> dict | None:
    from mc import desk_engine_schemas
    return desk_engine_schemas.model_inputs(ENGINE_ID, 'video', model_id)


def scene_refusal(model_id: str, *, has_picture: bool, aspect_ratio: str) -> str | None:
    """Why this model cannot make this scene, or None. No price call, no network:
    read the contract first (`load`) for a model that has none yet. A scene
    longer or shorter than the model offers is not a refusal: the length is
    rounded and shown (see `changes`)."""
    found = verdict(model_id)
    if found is None:
        return UNREAD_REASON
    if found.state != RENDERABLE:
        return found.reason
    if aspect_ratio not in found.ratios and not (aspect_ratio == '1:1' and '16:9' in found.ratios):
        return f'This model cannot do {aspect_ratio} (it does {", ".join(found.ratios)})'
    if found.needs_picture and not has_picture:
        return 'This model needs a picture, and this scene has none'
    inputs = _inputs(model_id) or {}
    if has_picture and not (inputs.get('picture_ready')
                            and (inputs.get('first_frame') or inputs.get('reference_images_max'))):
        return inputs.get('picture_refusal') or 'This model takes no picture, and this scene has one'
    return None


def _label(record: dict, model_id: str) -> str:
    from mc import desk_engines as engines
    name = record.get('result', {}).get('name')
    return engines._safe(name, 128) if isinstance(name, str) and name.strip() else model_id


def resolve(model_id: str):
    """A `ModelDescriptor` for a renderable contract, else None. No network."""
    from mc import desk_engines as engines
    record = _record(model_id)
    if record is None:
        return None
    inputs = _inputs(model_id)
    found = judge(record.get('result'), model_id, inputs)
    if found.state != RENDERABLE or inputs is None:
        return None
    return engines.ModelDescriptor(
        model_id=model_id, kind='video', label=_label(record, model_id), inputs=inputs,
        durations_sec=list(found.durations), aspect_ratios=list(found.ratios),
        price={'unit': 'credit', 'usd': {}, 'read': record.get('captured_at')},
        vendor={'adapter': ENGINE_ID, 'from_contract': True, 'needs_picture': found.needs_picture})


def refine(model):
    """A hand-listed video model takes its lengths and shapes from the contract
    too, once one is cached: the person then sees the length that is really made."""
    record = _record(model.model_id)
    result = record.get('result') if record else None
    if model.kind != 'video' or not isinstance(result, dict) or result.get('id') != model.model_id:
        return model
    params = result.get('parameters')
    params = [p for p in params if isinstance(p, dict)] if isinstance(params, list) else []
    changes = {}
    if durations := _durations(result, params):
        changes['durations_sec'] = list(durations)
    if ratios := _ratios(result, params):
        changes['aspect_ratios'] = list(ratios)
    return replace(model, **changes) if changes else model


def why_not(model_id: str) -> str:
    found = verdict(model_id)
    if found is None:
        return NO_CONTRACT_REASON
    return found.reason or NO_CONTRACT_REASON


def readable(engine_id: str, model_id: str | None) -> str | None:
    """`model_id` when a contract may be read for it: a choice on this engine
    whose id is a plain identifier. The read is free and submits nothing."""
    if engine_id != ENGINE_ID or not isinstance(model_id, str) or not _MODEL_ID.fullmatch(model_id):
        return None
    return model_id


# -- reading a contract (one free catalogue call) -----------------------------

def read_contract(model_id: str, *, project_id: str | None, unattended: bool) -> None:
    """Make sure a fresh contract is cached, if the vendor will give one. Uses
    the connection's own vault rules; a fresh record makes no call at all."""
    from mc import desk_engines as engines, desk_engine_schemas
    if not readable(ENGINE_ID, model_id):
        return
    creds = engines._creds(ENGINE_ID, project_id, unattended)
    with _read_lock:
        desk_engine_schemas.ensure(ENGINE_ID, token=creds.secret, project_id=project_id,
                                   unattended=unattended, model_id=model_id, kind='video')


def load(engine_id: str, model_id: str, *, project_id: str | None, unattended: bool):
    """The descriptor for a model chosen for a render, reading its contract if
    needed. Raises `Refused` with the specific reason."""
    from mc import desk_engines as engines
    if not readable(engine_id, model_id):
        raise engines.Refused('unknown_model', f'{engine_id} has no model {model_id!r}', 400)
    read_contract(model_id, project_id=project_id, unattended=unattended)
    model = engines.get_model(engine_id, model_id)
    if model is None:
        _log(f'[desk_higgsfield_models] not renderable: {model_id}', flush=True)
        raise engines.Refused('unknown_model', why_not(model_id), 400)
    return model


def _stored(model_id: str, kind: str):
    """A descriptor that names a model and nothing else about what it can do."""
    from mc import desk_engines as engines
    return engines.ModelDescriptor(model_id=model_id, kind=kind, label=model_id,
                                   vendor={'adapter': ENGINE_ID})


def last_known(engine_id: str, model_id: str):
    """For queuing a render the person just priced: a record past its 24 hours
    still names a video model. The worker reads it again and judges it before
    anything is sent."""
    from mc import desk_engines as engines
    model = engines.get_model(engine_id, model_id)
    if model is None and readable(engine_id, model_id) and _record(model_id, stale_ok=True) is not None:
        model = _stored(model_id, 'video')
    return model


def job_model(job: dict):
    """A submitted job stays pollable and downloadable whatever has happened to
    its model since: polling needs only the engine and the stored job ids."""
    if job.get('engine_id') != ENGINE_ID:
        return None
    return _stored(str(job.get('model_id')), job.get('kind') or 'video')


# -- what changes between what was asked and what is made ----------------------

_SHOWN = {'duration': ('length', ' s'), 'aspect_ratio': ('shape', '')}


def _plain(key: str, value: object) -> str | None:
    if key == 'duration':
        secs = _seconds(value)
        return None if secs is None else str(secs)
    return value if isinstance(value, str) and re.fullmatch(r'\d{1,2}:\d{1,2}', value) else None


def adjusted(adjustments: object) -> list[str]:
    """The vendor's `adjustments` as plain words, built from numbers and ratios
    only: its `reason` text is never shown."""
    if not isinstance(adjustments, dict):
        return []
    out = []
    for key in sorted(k for k in adjustments if k in _SHOWN):
        node = adjustments[key]
        node = node if isinstance(node, dict) else {}
        word, unit = _SHOWN[key]
        used, asked = _plain(key, node.get('used')), _plain(key, node.get('requested'))
        out.append(f'Higgsfield changes the {word}'
                   + (f' from {asked}{unit}' if asked else '') + (f' to {used}{unit}' if used else ''))
    if any(k not in _SHOWN for k in adjustments):
        out.append('Higgsfield changes another setting of this request')
    return out


def changes(engine_id: str, rows: list[dict]) -> list[str]:
    """One line per scene whose length or shape will not be what was asked."""
    out = []
    if engine_id != ENGINE_ID:
        return out
    for row in rows:
        scene, sent = row['scene'], row['req'].duration_sec
        asked = math.ceil(float(row.get('requested_sec') or 0))
        lines = [f'made {sent} s long (the scene is set to {asked} s)'] if asked and sent and sent != asked else []
        lines += adjusted(getattr(row['est'], 'adjustments', None))
        if lines:
            label = (scene.get('label') or '').strip() or 'Scene'
            out.append(f'{label}: {"; ".join(lines)}')
    return out


def check_picture_quote(before: object, after: object) -> None:
    """A length or shape change that appears only once the picture is priced was
    never shown to the person, so nothing is generated."""
    from mc import desk_engines as engines
    new = [line for line in adjusted(after) if line not in adjusted(before)]
    if new:
        raise engines.EngineError('engine', 'Once the picture was added: ' + '; '.join(new)
                                  + '. That was not shown before Render, so nothing was generated.')


# -- the picker's list ---------------------------------------------------------

def annotate(models: list[dict], engine_id: str, kind: str) -> list[dict]:
    """Mark the discovered Higgsfield video list from contracts already cached
    (never reading one here) and make repeated names tellable apart."""
    if engine_id != ENGINE_ID:
        return models
    from mc import desk_engines as engines, desk_engine_schemas
    listed = {m.model_id for m in engines.ENGINES[ENGINE_ID].models}
    if kind == 'video':
        with desk_engine_schemas.one_read():      # up to four reads a model otherwise
            for model in models:
                if model['model_id'] not in listed:
                    model.update(public_state(model['model_id']))
    names = [m.get('label') for m in models]
    for model in models:
        if names.count(model.get('label')) > 1:
            model['label'] = f'{model["label"]} ({model["model_id"].replace("_", " ")})'
    return models


def public_state(model_id: str) -> dict:
    """What the picker needs for one model, from the cache alone."""
    found = verdict(model_id)
    if found is None:
        return {'render_supported': False, 'contract_state': 'unread', 'why': UNREAD_REASON}
    model = resolve(model_id) if found.state == RENDERABLE else None
    if model is None:
        return {'render_supported': False, 'why': found.reason or NO_CONTRACT_REASON,
                'contract_state': found.state if found.state != RENDERABLE else REFUSED}
    return {'render_supported': True, 'contract_state': RENDERABLE, 'why': '', 'inputs': model.inputs,
            'durations_sec': model.durations_sec, 'aspect_ratios': model.aspect_ratios,
            'needs_picture': found.needs_picture}


def check(model_id: str, *, project_id: str | None, unattended: bool) -> dict:
    """The picker's one-model question: read the contract, say what it means."""
    from mc import desk_engines as engines
    if not readable(ENGINE_ID, model_id):
        raise engines.Refused('invalid_input', 'That is not a model ID', 400)
    if any(m.model_id == model_id for m in engines.ENGINES[ENGINE_ID].models):
        return {'model_id': model_id, 'render_supported': True, 'contract_state': RENDERABLE, 'why': ''}
    read_contract(model_id, project_id=project_id, unattended=unattended)
    state = public_state(model_id)
    if state['contract_state'] == 'unread':
        # Still `unread`, so the next choice asks again.
        state['why'] = NO_CONTRACT_REASON
    return {'model_id': model_id, **state}
