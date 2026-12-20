"""Claude Code 2.1.300+ writes `api-request`, `api-request-blob` and
`api-request-shape` records into the session .jsonl alongside the
conversation. A blob record carries `message: {role, content}` with copies of
the thinking / tool_use / tool_result / text blocks, and the shape record
carries the whole system prompt.

Two readers took them for conversation:
- `_scribe_render_lines` (Scribe full + delta pass, Distiller) rendered every
  blob block a second time (+27% characters, ACTION lines 115 -> 171 on a real
  2026-10-16 transcript).
- `_search_project_transcripts` counted blob lines as extra hits and matched a
  session on its system prompt alone.
"""
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


NEEDLE = 'QUOKKA-MERIDIAN-PHRASE'

_ASSISTANT_BLOCKS = [
    {'type': 'thinking', 'thinking': f'plan the {NEEDLE} step'},
    {'type': 'tool_use', 'id': 't1', 'name': 'Bash',
     'input': {'command': 'echo hi'}},
    {'type': 'text', 'text': f'done with {NEEDLE}'},
]
_USER_BLOCKS = [
    {'type': 'tool_result', 'tool_use_id': 't1', 'content': 'hi'},
]


def _conversation_lines():
    return [
        json.dumps({'type': 'user',
                    'message': {'role': 'user',
                                'content': f'please run the {NEEDLE} step'}}),
        json.dumps({'type': 'assistant',
                    'message': {'role': 'assistant',
                                'content': _ASSISTANT_BLOCKS}}),
        json.dumps({'type': 'user',
                    'message': {'role': 'user', 'content': _USER_BLOCKS}}),
    ]


def _api_request_lines(system_text=''):
    return [
        json.dumps({'type': 'api-request-shape', 'shapeHash': 'h1',
                    'version': '2.1.300',
                    'shape': {'system': [{'type': 'text',
                                          'text': system_text}]}}),
        json.dumps({'type': 'api-request', 'id': 'r1', 'shapeHash': 'h1',
                    'version': '2.1.300', 'params': {'model': 'x'}}),
        json.dumps({'type': 'api-request-blob', 'hash': 'b1',
                    'message': {'role': 'assistant',
                                'content': _ASSISTANT_BLOCKS}}),
        json.dumps({'type': 'api-request-blob', 'hash': 'b2',
                    'message': {'role': 'user', 'content': _USER_BLOCKS}}),
    ]


# ── Scribe / Distiller renderer ──────────────────────────────────────────────

def test_scribe_render_ignores_api_request_records():
    from mc.memory import _scribe_render_lines

    plain = _scribe_render_lines(_conversation_lines())
    mixed = _scribe_render_lines(_conversation_lines()
                                 + _api_request_lines(f'system {NEEDLE}'))

    # Sanity: the conversation itself still renders every block kind.
    assert plain.count('THINKING:') == 1
    assert plain.count('ACTION Bash:') == 1
    assert plain.count('RESULT: hi') == 1
    assert plain.count('ASSISTANT:') == 1
    # The blob copies add nothing.
    assert mixed == plain


def test_scribe_render_blob_only_renders_nothing():
    from mc.memory import _scribe_render_lines

    assert _scribe_render_lines(_api_request_lines()) == ''


# ── chat search ──────────────────────────────────────────────────────────────

def _wire_search(tmp_path, monkeypatch):
    from mc.blueprints import agent_routes
    from mc.memory import _encode_project_path

    monkeypatch.setenv('CLAYRUNE_HOME', str(tmp_path / '.clayrune'))
    (tmp_path / '.clayrune').mkdir(parents=True, exist_ok=True)
    workspace = tmp_path / 'ws'
    workspace.mkdir()
    tdir = tmp_path / 'claude_home' / _encode_project_path(str(workspace))
    tdir.mkdir(parents=True)
    monkeypatch.setattr(agent_routes, 'CLAUDE_HOME', tmp_path / 'claude_home')
    monkeypatch.setattr(agent_routes, '_encode_project_path',
                        _encode_project_path)
    monkeypatch.setattr(agent_routes, '_conversation_cutover', None)
    return agent_routes, workspace, tdir


def test_search_does_not_count_api_request_copies(tmp_path, monkeypatch):
    agent_routes, workspace, tdir = _wire_search(tmp_path, monkeypatch)
    (tdir / 'with-blobs.jsonl').write_text(
        '\n'.join(_conversation_lines() + _api_request_lines()) + '\n',
        encoding='utf-8')
    (tdir / 'plain.jsonl').write_text(
        '\n'.join(_conversation_lines()) + '\n', encoding='utf-8')

    hits = {h['csid']: h for h in agent_routes._search_project_transcripts(
        {'project_path': str(workspace)}, NEEDLE, limit=50)}
    assert set(hits) == {'with-blobs', 'plain'}
    assert hits['with-blobs']['matches'] == hits['plain']['matches'] == 2
    assert NEEDLE in hits['with-blobs']['snippet']


def test_search_does_not_match_on_system_prompt_alone(tmp_path, monkeypatch):
    agent_routes, workspace, tdir = _wire_search(tmp_path, monkeypatch)
    convo = [json.dumps({'type': 'user',
                         'message': {'role': 'user',
                                     'content': 'an unrelated question'}})]
    (tdir / 'prompt-only.jsonl').write_text(
        '\n'.join(_api_request_lines(f'You manage {NEEDLE}') + convo) + '\n',
        encoding='utf-8')

    hits = agent_routes._search_project_transcripts(
        {'project_path': str(workspace)}, NEEDLE, limit=50)
    assert hits == []
