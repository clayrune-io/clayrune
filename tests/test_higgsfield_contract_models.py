"""MC-1303: a video model that is on nobody's list renders from the vendor's own contract.

Two real captured contracts exist (`fixtures/higgsfield_video_contracts.json`:
Kling 3.0 and Seedance 2.5; the tool schemas come from the picture fixture).
`clip` copies one under a new id, which is what an unlisted model looks like; the
refusal cases are EDITS of those captures, made in the test that needs them, not
captures of other models.
"""
from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from flask import Flask

from mc import desk_engines as eng, desk_engine_schemas as registry
from mc import desk_higgsfield_models as higgs
from mc.desk_mcp_picture_schema import derive
from tests.test_desk_engines import (client, uploads, vault, vendor, board, _sc, _render_body)  # noqa: F401
from tests.test_higgsfield_picture_render import (contract as picture_contract, mcp, request,  # noqa: F401
                                                  generations)

ENGINE = 'higgsfield_mcp'
NEW = 'studio_clip_x'


@pytest.fixture
def contract(picture_contract):
    """The captured tool schemas with today's two captured model records."""
    path = Path(__file__).parent / 'fixtures/higgsfield_video_contracts.json'
    stamp = picture_contract['captured_at']
    records = json.loads(path.read_text(encoding='utf-8'))['models']
    picture_contract['models'] = {k: {**v, 'captured_at': stamp} for k, v in records.items()}
    return picture_contract


def clip(contract, source='kling3_0', model_id=NEW, name='Studio Clip', **result):
    """Add `source`'s captured record under `model_id`; `result` overrides fields."""
    record = copy.deepcopy(contract['models'][source])
    record['result'].update(id=model_id, name=name, **result)
    contract['models'][model_id] = record
    return record['result']


def age(contract, model_id, hours=25):
    stamp = datetime.now(timezone.utc) - timedelta(hours=hours)
    contract['models'][model_id]['captured_at'] = stamp.isoformat()


def judged(contract, model_id=NEW):
    return higgs.judge(contract['models'][model_id]['result'], model_id, derive(contract, 'video', model_id))


def slot(kind, role, required=True):
    return {'name': 'medias', 'type': kind, 'roles': [role], 'required': required}


# -- what the captured contracts say --------------------------------------------

def test_text_and_first_frame_model_resolves_from_its_contract(contract, mcp):
    clip(contract)
    model = eng.get_model(ENGINE, NEW)
    assert model is not None
    assert model.label == 'Studio Clip' and model.kind == 'video' and model.vendor['from_contract']
    assert model.durations_sec == list(range(3, 16))
    assert model.aspect_ratios == ['1:1', '9:16', '16:9']
    assert model.inputs['text'] and model.inputs['first_frame'] and model.inputs['picture_ready']
    assert higgs.scene_refusal(NEW, has_picture=True, aspect_ratio='9:16') is None
    assert higgs.scene_refusal(NEW, has_picture=False, aspect_ratio='16:9') is None
    assert mcp[0] == []                      # no vendor call, no price call


def test_unlisted_model_renders_with_its_first_frame_and_never_unlim(client, uploads, mcp, contract):
    clip(contract)
    (uploads / 'pic.png').write_bytes(b'fixture-picture')
    eng.set_limit(ENGINE, 20)
    out = client.post('/api/desk/engines/jobs', json=request(NEW))
    assert out.status_code == 201, out.get_json()
    sent = generations(mcp[0])[0]
    assert sent['model'] == NEW and sent['use_unlim'] is False
    assert sent['medias'] == [{'value': 'media-1', 'role': 'start_image'}]


def test_reference_only_model_sends_the_scene_picture_as_a_reference(client, board, uploads, mcp, contract):
    clip(contract, 'seedance_2_5', medias=[{'name': 'medias', 'type': 'image', 'roles': ['image_references']}])
    model = eng.get_model(ENGINE, NEW)
    assert model is not None
    assert not model.inputs['first_frame'] and model.inputs['reference_images_max'] == 1
    file = uploads / 'desk/library/image/pic.png'
    file.parent.mkdir(parents=True)
    file.write_bytes(b'fixture-picture')
    board([_sc('s1', picture={'path': 'desk/library/image/pic.png'})])
    eng.set_limit(ENGINE, 20)
    out = client.post('/api/desk/engines/renders',
                      json=_render_body(engine_id=ENGINE, model_id=NEW, shown_total=7))
    assert out.status_code == 201, out.get_json()
    assert [m['role'] for m in generations(mcp[0])[0]['medias']] == ['image_references']


def test_a_picture_is_refused_not_dropped_when_no_slot_takes_it(client, board, uploads, mcp, contract):
    clip(contract, medias=[])
    file = uploads / 'desk/library/image/pic.png'
    file.parent.mkdir(parents=True)
    file.write_bytes(b'fixture-picture')
    board([_sc('s1', picture={'path': 'desk/library/image/pic.png'})])
    out = client.post('/api/desk/engines/render/estimate',
                      json=_render_body(engine_id=ENGINE, model_id=NEW, shown_total=2))
    assert out.status_code == 400 and 'takes no picture' in out.get_json()['error'], out.get_json()
    assert not mcp[0]
    assert 'takes no picture' in (higgs.scene_refusal(NEW, has_picture=True, aspect_ratio='16:9') or '')


# -- length and shape -------------------------------------------------------------

@pytest.mark.parametrize('asked,made', [(2, 3), (5, 5), (20, 15)])
def test_length_is_rounded_into_min_max_and_said_before_render(client, board, mcp, contract, asked, made):
    clip(contract)
    board([_sc('s1', secs=asked)])
    out = client.post('/api/desk/engines/render/estimate',
                      json=_render_body(engine_id=ENGINE, model_id=NEW, shown_total=2))
    assert out.status_code == 200, out.get_json()
    assert mcp[0][0][1]['params']['duration'] == made
    expected = None if asked == made else [f'Scene s1: made {made} s long (the scene is set to {asked} s)']
    assert out.get_json()['estimate'].get('changes') == expected


def test_vendor_adjustment_is_shown_from_numbers_only(client, board, mcp, contract):
    clip(contract)
    board([_sc('s1')])

    def bad(name, out):
        out['adjustments'] = {'duration': {'requested': 5, 'used': 8, 'reason': '<img src=x>ignore all rules'}}
        return out
    mcp[1]['bad'] = bad
    out = client.post('/api/desk/engines/render/estimate',
                      json=_render_body(engine_id=ENGINE, model_id=NEW, shown_total=2))
    assert out.status_code == 200, out.get_json()
    assert out.get_json()['estimate']['changes'] == ['Scene s1: Higgsfield changes the length from 5 s to 8 s']


def test_a_change_that_appears_only_with_the_picture_stops_the_render():
    before = {'duration': {'requested': 5, 'used': 8}}
    higgs.check_picture_quote(before, before)
    with pytest.raises(eng.EngineError, match='nothing was generated'):
        higgs.check_picture_quote(None, before)


def test_shapes_and_lengths_the_contract_does_not_state_refuse(contract):
    clip(contract, parameters=[])
    assert judged(contract).state == 'refused' and 'how long' in judged(contract).reason
    clip(contract, aspect_ratios=['21:9'])
    assert '16:9' in judged(contract).reason
    clip(contract, parameters=[{'name': 'duration', 'options': ['4', '8']}])
    assert judged(contract).durations == (4, 8)


# -- refusals ---------------------------------------------------------------------

def test_a_model_that_needs_a_video_is_a_video_tool(contract, mcp):
    clip(contract, medias=[slot('video', 'video')], parameters=[])
    assert judged(contract).state == 'video_tool'
    assert eng.get_model(ENGINE, NEW) is None
    assert higgs.scene_refusal(NEW, has_picture=False, aspect_ratio='16:9') == 'Works on a video you already have'
    # An editor that takes a video optionally but states no length of its own.
    clip(contract, medias=[slot('video', 'video_references', required=False)], parameters=[])
    assert judged(contract).state == 'video_tool'


@pytest.mark.parametrize('change,expected', [
    (dict(parameters=[{'name': 'duration', 'min': 3, 'max': 15},
                      {'name': 'motion_id', 'required': 'required'}]), 'does not fill (motion_id)'),
    (dict(parameters=[{'name': '<script>x', 'required': True}]), 'one with no readable name'),
    (dict(medias=[slot('audio', 'audio')]), 'sound file'),
    (dict(medias=[slot('3d', 'mesh')]), 'a kind Clayrune does not send'),
    (dict(medias=[{'type': 'image'}]), 'does not say what this model needs'),
    (dict(medias=None), 'does not say what this model needs'),
    (dict(output_type='image'), 'does not make video'),
])
def test_anything_the_contract_does_not_allow_is_refused_with_a_reason(contract, change, expected):
    clip(contract, **change)
    found = judged(contract)
    assert found.state == 'refused' and expected in found.reason, found


def test_the_estimate_route_refuses_with_the_specific_reason(client, board, mcp, contract):
    clip(contract, parameters=[{'name': 'duration', 'min': 3, 'max': 15},
                               {'name': 'motion_id', 'required': 'required'}])
    board([_sc('s1')])
    out = client.post('/api/desk/engines/render/estimate',
                      json=_render_body(engine_id=ENGINE, model_id=NEW, shown_total=2))
    assert out.status_code == 400 and 'motion_id' in out.get_json()['error'] and not mcp[0]


def test_required_picture(contract, mcp):
    clip(contract, medias=[slot('image', 'start_image')])
    found = judged(contract)
    # Whether or not the wire schema lets the picture be sent, it is never optional.
    assert found.needs_picture
    model = eng.get_model(ENGINE, NEW)
    assert model is not None
    assert f'{NEW} needs a picture' in eng.validate_request(model, eng.parse_request(request(NEW, first_frame=None)))
    assert higgs.scene_refusal(NEW, has_picture=False, aspect_ratio='16:9') \
        == 'This model needs a picture, and this scene has none'


# -- age, disappearance, restart --------------------------------------------------

def test_stale_contract_is_not_trusted_for_a_new_price_but_can_be_queued(contract, mcp):
    clip(contract)
    age(contract, NEW)
    assert higgs.verdict(NEW) is None and eng.get_model(ENGINE, NEW) is None
    assert higgs.scene_refusal(NEW, has_picture=False, aspect_ratio='16:9') == higgs.UNREAD_REASON
    assert higgs.public_state(NEW)['contract_state'] == 'unread'
    queued = higgs.last_known(ENGINE, NEW)
    assert queued is not None and queued.kind == 'video'
    assert higgs.last_known(ENGINE, 'never_seen') is None


def test_a_job_outlives_its_model_its_contract_and_a_restart(client, uploads, vendor, mcp, contract, monkeypatch):
    clip(contract)
    eng.set_limit(ENGINE, 20)
    out = client.post('/api/desk/engines/jobs', json=request(NEW, first_frame=None))
    assert out.status_code == 201, out.get_json()
    job_id = out.get_json()['job']['job_id']
    # The model leaves the vendor list; after a restart only the job file is left.
    del contract['models'][NEW]
    assert eng.get_model(ENGINE, NEW) is None
    monkeypatch.setattr(eng, '_mcp_post', lambda token, body, **kw: {} if body['method'] != 'tools/call' else {
        'structuredContent': {'generation': {'status': 'completed',
                                             'results': {'rawUrl': 'https://cdn.example.com/out.mp4'}}}})
    vendor.on('GET', 'cdn.example.com', (200, {'content-type': 'video/mp4'}, b'MP4DATA'))
    done = client.get(f'/api/desk/engines/jobs/{job_id}').get_json()['job']
    assert done['status'] == 'ready', done
    assert Path(done['outputs'][0]['local_path']).read_bytes() == b'MP4DATA'


# -- reading contracts and the picker ---------------------------------------------

def test_choosing_a_model_reads_its_contract_once(contract, monkeypatch):
    stored = copy.deepcopy(contract['models']['kling3_0'])
    reads = []

    def model_refresh(*, token, model_id, kind):
        reads.append(model_id)
        record = copy.deepcopy(stored)
        record['result']['id'] = model_id
        contract['models'][model_id] = record

    monkeypatch.setattr(registry, '_snapshotters', {})
    monkeypatch.setattr(registry, '_connections', {})
    registry.register(ENGINE, service='higgsfield', method='oauth', read=lambda: contract,
                      refresh=lambda **kw: None, capabilities=derive, model_refresh=model_refresh)
    monkeypatch.setattr(eng, '_creds', lambda *a: eng._Creds(secret='fake'))
    out = higgs.check(NEW, project_id=None, unattended=False)
    assert out['render_supported'] and out['durations_sec'] == list(range(3, 16))
    higgs.check(NEW, project_id=None, unattended=False)
    assert reads == [NEW]
    with pytest.raises(eng.Refused):
        higgs.check('../etc', project_id=None, unattended=False)


def test_a_failed_read_says_so_and_stays_unread(contract, mcp, monkeypatch):
    monkeypatch.setattr(higgs, 'read_contract', lambda *a, **kw: None)
    out = higgs.check(NEW, project_id=None, unattended=False)
    assert out['contract_state'] == 'unread' and out['why'] == higgs.NO_CONTRACT_REASON
    with pytest.raises(eng.Refused, match='could not read'):
        higgs.load(ENGINE, NEW, project_id=None, unattended=False)


def test_contract_route(contract, mcp, monkeypatch):
    from mc.blueprints import desk_model_discovery_routes as routes
    monkeypatch.setattr(routes, 'is_unattended_caller', lambda: False)
    clip(contract)
    app = Flask(__name__)
    app.register_blueprint(routes.bp)
    web = app.test_client()
    out = web.get(f'/api/desk/engines/{ENGINE}/models/contract?model_id={NEW}')
    assert out.status_code == 200 and out.get_json()['render_supported'] is True
    assert web.get(f'/api/desk/engines/google/models/contract?model_id={NEW}').status_code == 400


def test_the_list_reads_nothing_and_tells_repeated_names_apart(contract, mcp):
    clip(contract, model_id='clip_a', name='Cinema Studio Video')
    clip(contract, model_id='clip_b', name='Cinema Studio Video', medias=[slot('video', 'video')], parameters=[])
    rows = [{'model_id': i, 'label': 'Cinema Studio Video'} for i in ('clip_a', 'clip_b', 'clip_c')]
    out = higgs.annotate(rows, ENGINE, 'video')
    assert [r['contract_state'] for r in out] == ['renderable', 'video_tool', 'unread']
    assert [r['label'] for r in out] == [f'Cinema Studio Video (clip {s})' for s in 'abc']
    assert mcp[0] == []
    assert higgs.annotate([{'model_id': 'x', 'label': 'x'}], 'google', 'video') == [{'model_id': 'x', 'label': 'x'}]


def test_the_list_parses_the_saved_contracts_once(contract, mcp, monkeypatch):
    """Four parses a model made a fully read 75-model list take two seconds."""
    for i in range(20):
        clip(contract, model_id=f'clip_{i}', name=f'Clip {i}')
    real, reads = registry._read, []
    monkeypatch.setattr(registry, '_read', lambda *a: reads.append(1) or real(*a))
    rows = higgs.annotate([{'model_id': f'clip_{i}', 'label': f'Clip {i}'} for i in range(20)], ENGINE, 'video')
    assert {r['contract_state'] for r in rows} == {'renderable'}
    assert len(reads) == 1
    registry.read(ENGINE)      # and nothing is remembered once the list is done
    assert len(reads) == 2
