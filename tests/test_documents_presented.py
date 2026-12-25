"""The Documents tab's default list: plans, and documents an agent PRESENTED to
a person in a chat (mc/documents_presented.py).

Ron, 2026-12-24: "documents section is meant to show only documents relevant to
the users, plans and drafts suggested by the agent to the user and for that
matter, any document an agent generated which was presented on the main chat
interface".
"""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc import documents_presented as dp  # noqa: E402
from mc import documents_tab as dt  # noqa: E402
from test_documents_tab import _seed_written_doc, _transcript_dir_for, env  # noqa: E402,F401


@pytest.fixture()
def record(env, monkeypatch):
    """What the server has on record about chats: agent log and incognito marks."""
    monkeypatch.setattr(dt, 'opened_path', lambda: env.data_dir.parent / 'opened.json')
    log, incognito = [], {}
    monkeypatch.setattr(env.ar, '_plans_cached_log', lambda pid: log)
    monkeypatch.setattr(env.art, '_load_incognito_registry', lambda: incognito)

    def add(csid, trigger='manual', **extra):
        log.append({'session_id': 'mc-' + csid, 'claude_session_id': csid,
                    'trigger_type': trigger, **extra})
    add.log, add.incognito = log, incognito
    return add


def _file(env, rel, text=None):
    """A file that lands however it lands: no Write/Edit call anywhere."""
    p = env.project_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text if text is not None else f'# {p.stem}\n', encoding='utf-8')
    return str(p)


def _reply(text, ts='2026-09-01T00:00:00Z', **extra):
    return {'type': 'assistant', 'timestamp': ts, 'entrypoint': 'sdk-cli',
            'message': {'content': [{'type': 'text', 'text': text}]}, **extra}


def _user(content):
    return {'type': 'user', 'timestamp': '2026-09-01T00:00:00Z', 'message': {'content': content}}


def _chat(env, csid, *lines, sub=''):
    d = _transcript_dir_for(env)
    if sub:
        d = d / sub
        d.mkdir(parents=True, exist_ok=True)
    (d / f'{csid}.jsonl').write_text(''.join(json.dumps(x) + '\n' for x in lines),
                                     encoding='utf-8')


def _listing(env, view=''):
    res = env.client.get('/api/project/p1/documents' + (f'?view={view}' if view else ''))
    assert res.status_code == 200, res.get_json()
    return res.get_json()


def _rels(rows):
    return sorted(r['location'].replace('\\', '/') for r in rows)


# ── what counts as presented ─────────────────────────────────────────────────

def test_a_file_marker_lists_the_document_whatever_wrote_it(env, record):
    path = _file(env, 'docs/desk_v1/PLAN.md', '# The plan\n')
    record('c1')
    _chat(env, 'c1', _reply(f'Here it is:\n[file:{path}]'))
    got = _listing(env)
    assert _rels(got) == ['docs/desk_v1/PLAN.md']
    row = got[0]
    assert row['title'] == 'The plan' and row['kind'] == 'doc' and row['deletable'] is False
    assert row['session_id'] == 'mc-c1' and row['conversation_id'] == 'c1'
    assert row['ts'] == '2026-09-01T00:00:00Z'


def test_the_marker_label_is_the_title_and_the_newest_presentation_dates_it(env, record):
    path = _file(env, 'docs/BOARD.md')
    record('c1')
    record('c2')
    _chat(env, 'c1', _reply(f'[file:{path}|Movie 3 storyboard]', ts='2026-09-01T00:00:00Z'))
    _chat(env, 'c2', _reply(f'Still at `{path}`.', ts='2026-09-03T00:00:00Z'))
    got = _listing(env)
    assert len(got) == 1
    assert got[0]['title'] == 'Movie 3 storyboard'
    assert got[0]['ts'] == '2026-09-03T00:00:00Z' and got[0]['conversation_id'] == 'c2'


@pytest.mark.parametrize('form', ['{p}', '`{p}`', 'see {p}.', '`{p}:42`', '"{p}"', '**Draft:** {p},'])
def test_a_full_path_in_the_reply_text_counts(env, record, form):
    path = _file(env, 'docs/NOTES.md')
    record('c1')
    _chat(env, 'c1', _reply('Written. ' + form.format(p=path)))
    assert _rels(_listing(env)) == ['docs/NOTES.md']


def test_a_quoted_path_with_spaces_counts(env, record):
    path = _file(env, 'docs/my notes/Big Draft.md')
    record('c1')
    _chat(env, 'c1', _reply(f'It is in `{path}`'))
    assert _rels(_listing(env)) == ['docs/my notes/Big Draft.md']


def test_readable_types_count_and_pictures_code_and_logs_do_not(env, record):
    names = ['a.txt', 'b.html', 'c.pdf', 'd.docx', 'e.png', 'f.mp4', 'g.py', 'h.log', 'i.json']
    paths = [_file(env, f'docs/{n}') for n in names]
    record('c1')
    _chat(env, 'c1', _reply('\n'.join(f'[file:{p}]' for p in paths)))
    assert _rels(_listing(env)) == ['docs/a.txt', 'docs/b.html', 'docs/c.pdf', 'docs/d.docx']


def test_a_presented_date_comes_newest_first(env, record):
    old, new = _file(env, 'docs/old.md'), _file(env, 'docs/new.md')
    record('c1')
    _chat(env, 'c1', _reply(f'[file:{old}]', ts='2026-09-01T00:00:00Z'),
          _reply(f'[file:{new}]', ts='2026-09-02T00:00:00Z'))
    assert [r['filename'] for r in _listing(env)] == ['new.md', 'old.md']


def test_written_but_never_presented_is_only_under_all_agent_files(env, record):
    _seed_written_doc(env)
    assert _listing(env) == []
    assert _rels(_listing(env, 'all')) == ['docs/SPEC.md']


# ── what does not count ──────────────────────────────────────────────────────

@pytest.mark.parametrize('trigger,extra', [
    ('agent', {}), ('dispatch', {}), ('hivemind', {}), ('schedule', {}), ('steward', {}),
    ('manual', {'source': 'agent'}),
])
def test_a_dispatched_or_unattended_run_does_not_count(env, record, trigger, extra):
    path = _file(env, 'docs/a.md')
    record('c1', trigger, **extra)
    _chat(env, 'c1', _reply(f'[file:{path}]'))
    assert _listing(env) == []


def test_a_dispatched_chat_the_person_then_joined_counts(env, record):
    path = _file(env, 'docs/a.md')
    record('c1', 'agent', human_joined=True)
    _chat(env, 'c1', _reply(f'[file:{path}]'))
    assert _rels(_listing(env)) == ['docs/a.md']


def test_the_usage_ledger_covers_runs_older_than_the_log(env, record):
    path = _file(env, 'docs/a.md')
    _chat(env, 'c1', _reply(f'[file:{path}]'))
    db = sqlite3.connect(env.data_dir.parent / 'usage_breakdown.sqlite')
    db.execute('CREATE TABLE session_fact (session_id TEXT, project_id TEXT, trigger_type TEXT)')
    db.execute("INSERT INTO session_fact VALUES ('c1', 'p1', 'schedule')")
    db.commit()
    db.close()
    assert _listing(env) == []


@pytest.mark.parametrize('first', [
    '[Steward cycle] do the next thing', 'You are the orchestrator of a hivemind.',
    'From Dave (mission_control session 2c7dd59faa64), BUILD this.',
])
def test_an_unrecorded_run_no_person_started_does_not_count(env, record, first):
    path = _file(env, 'docs/a.md')
    _chat(env, 'c1', _user(first), _reply(f'[file:{path}]'))
    assert _listing(env) == []


def test_incognito_never_counts(env, record):
    path = _file(env, 'docs/a.md')
    record('c1')
    record('c2', incognito=True)
    _chat(env, 'c1', _reply(f'[file:{path}]'))
    _chat(env, 'c2', _reply(f'[file:{path}]'))
    record.incognito['c1'] = 'stamp'
    assert _listing(env) == []


def test_an_unreadable_incognito_registry_lists_nothing_presented(env, record, monkeypatch):
    path = _file(env, 'docs/a.md')
    record('c1')
    _chat(env, 'c1', _reply(f'[file:{path}]'))
    monkeypatch.setattr(env.art, '_load_incognito_registry', lambda: None)
    assert _listing(env) == []


def test_paths_the_person_typed_and_tool_traffic_do_not_count(env, record):
    path = _file(env, 'docs/a.md')
    record('c1')
    _chat(env, 'c1',
          _user(f'please read [file:{path}]'),
          {'type': 'assistant', 'timestamp': '2026-09-01T00:00:00Z', 'message': {'content': [
              {'type': 'tool_use', 'name': 'Bash', 'id': 'b', 'input': {'command': f'cat "{path}"'}},
              {'type': 'thinking', 'thinking': f'[file:{path}]'}]}},
          _user([{'type': 'tool_result', 'tool_use_id': 'b', 'content': f'[file:{path}]'},
                 {'type': 'text', 'text': f'[file:{path}]'}]),
          _reply('<system-reminder>\n' + f'[file:{path}]\n</system-reminder>\nDone.'),
          _reply('Done.'))
    assert _listing(env) == []


def test_a_subagents_reply_does_not_count(env, record):
    path = _file(env, 'docs/a.md')
    record('parent')
    _chat(env, 'agent-x', _reply(f'[file:{path}]'), sub='parent/subagents')
    _chat(env, 'parent', _reply(f'[file:{path}]', isSidechain=True))
    assert _listing(env) == []


def test_a_deleted_file_and_a_secret_file_are_not_listed(env, record, tmp_path):
    secret = _file(env, 'docs/credentials.md')
    outside = tmp_path / 'outside.md'
    outside.write_text('# no', encoding='utf-8')
    record('c1')
    _chat(env, 'c1', _reply(f'[file:{env.project_path / "docs" / "gone.md"}] '
                            f'[file:{secret}] [file:{outside}]'))
    assert _listing(env) == []


@pytest.mark.parametrize('rel', ['docs/_journal/item.md', '_scratch/try.md', 'data/out.md',
                                 '.clayrune/agents/aaa/docs/w.md', 'static/index.html'])
def test_a_working_folder_counts_only_when_linked(env, record, rel):
    path = _file(env, rel)
    record('c1')
    _chat(env, 'c1', _reply(f'I logged it in {path}'))
    assert _listing(env) == []
    _chat(env, 'c1', _reply(f'I logged it in {path}'), _reply(f'[file:{path}]'))
    assert len(_listing(env)) == 1


# ── one file, one row ────────────────────────────────────────────────────────

def test_a_worktree_file_since_merged_shows_once_as_the_projects_file(env, record):
    copy = _file(env, '.clayrune/agents/aaa/docs/NEW.md')
    record('c1')
    _chat(env, 'c1', _reply(f'[file:{copy}]'))
    before = _listing(env)
    assert [r['unmerged'] for r in before] == [True]
    real = _file(env, 'docs/NEW.md')
    Path(copy).unlink()                                  # worktree cleaned up
    after = _listing(env)
    assert [r['path'] for r in after] == [str(Path(real).resolve())]
    assert 'unmerged' not in after[0]


def test_a_plan_that_was_presented_is_one_row(env, record):
    plan = env.plans / 'p.md'
    plan.write_text('# Plan\n', encoding='utf-8')
    record('c1', plan_file=str(plan), ts='2026-09-01T00:00:00Z')
    record('c2')
    _chat(env, 'c2', _reply(f'[file:{plan}|The rollout plan]', ts='2026-09-05T00:00:00Z'))
    got = _listing(env)
    assert [(r['kind'], r['title'], r['conversation_id']) for r in got] == [
        ('plan', 'The rollout plan', 'c2')]
    assert got[0]['deletable'] is True


def test_all_agent_files_folds_worktree_copies(env, record):
    from test_documents_tab import _write_transcript
    _file(env, 'CHANGELOG.md')
    copy = _file(env, '.clayrune/agents/aaa/CHANGELOG.md')
    only = _file(env, '.clayrune/agents/aaa/docs/ONLY.md')
    other = _file(env, '.clayrune/agents/bbb/docs/ONLY.md')
    d = _transcript_dir_for(env)
    for i, target in enumerate((str(env.project_path / 'CHANGELOG.md'), copy, only, other)):
        _write_transcript(d / f's{i}.jsonl', [(f'2026-09-0{i + 1}T00:00:00Z', [
            {'type': 'tool_use', 'name': 'Write', 'id': 't', 'input': {'file_path': target}}])])
    got = _listing(env, 'all')
    assert _rels(got) == ['CHANGELOG.md', 'docs/ONLY.md']
    only_row = next(r for r in got if r['filename'] == 'ONLY.md')
    assert only_row['unmerged'] is True and only_row['session_id'] == 's3'


# ── search covers the showing list ───────────────────────────────────────────

def test_search_covers_whichever_list_is_showing(env, record):
    shown = _file(env, 'docs/shown.md', '# Shown\n\nthe quarterly walrus budget\n')
    _seed_written_doc(env, rel='docs/unshown.md', content='walrus notes')
    record('c1')
    _chat(env, 'c1', _reply(f'[file:{shown}]'))

    def search(q, view=''):
        res = env.client.get(f'/api/project/p1/documents/search?q={q}&view={view}')
        assert res.status_code == 200
        return res.get_json()
    hits = search('walrus budget')
    assert [h['file'].replace('\\', '/') for h in hits] == ['docs/shown.md']
    assert hits[0]['line_start'] == 3 and '»walrus«' in hits[0]['snippet']
    assert [h['file'].replace('\\', '/') for h in search('walrus', 'all')] == ['docs/unshown.md']
    assert search('nothinghere') == [] and search('') == []


def test_a_failed_scan_is_an_error_not_an_empty_list(env, record, monkeypatch):
    def boom(*a, **k):
        raise OSError('disk gone')
    monkeypatch.setattr(env.art.get_runtime('claude'), 'scan_documents', boom)
    assert env.client.get('/api/project/p1/documents').status_code == 500
    assert env.client.get('/api/project/p1/documents/search?q=ab').status_code == 500


# ── the other engines ────────────────────────────────────────────────────────

_THREAD = '019a0000-1111-7222-8333-444455556666'


def test_codex_replies_count_and_its_exec_runs_do_not(env, record, monkeypatch):
    monkeypatch.setattr(dp, '_codex_cwd', {})
    path = _file(env, 'docs/a.md')
    home = env.art._CODEX_HOME / '2026' / '09' / '01'
    home.mkdir(parents=True)

    def rollout(originator, thread):
        lines = [
            {'type': 'session_meta', 'payload': {'id': thread, 'cwd': str(env.project_path),
                                                 'originator': originator}},
            {'type': 'response_item', 'timestamp': '2026-09-01T00:00:00Z', 'payload': {
                'type': 'message', 'role': 'assistant',
                'content': [{'type': 'output_text', 'text': f'[file:{path}]'}]}}]
        (home / f'rollout-2026-09-01T00-00-00-{thread}.jsonl').write_text(
            ''.join(json.dumps(x) + '\n' for x in lines), encoding='utf-8')

    rollout('codex_exec', _THREAD)
    assert _listing(env) == []
    rollout('codex_cli_rs', _THREAD.replace('019a', '019b'))
    got = _listing(env)
    assert [(r['engine'], _rels([r])[0]) for r in got] == [('codex', 'docs/a.md')]


def test_qwen_replies_count_for_a_recorded_chat_only(env, record):
    path = _file(env, 'docs/a.md')
    enc = env.art.ClaudeRuntime._encode_project_path(str(env.project_path)).lower()
    chats = dp.qwen_home() / enc / 'chats'
    chats.mkdir(parents=True)
    (chats / 'q1.jsonl').write_text(json.dumps({
        'type': 'assistant', 'timestamp': '2026-09-01T00:00:00Z',
        'message': {'parts': [{'thought': True, 'text': 'hm'},
                              {'text': f'[file:{path}]'}]}}) + '\n', encoding='utf-8')
    assert _listing(env) == []
    record.log.append({'session_id': 'mc-q', 'provider_session_id': 'q1',
                       'trigger_type': 'manual'})
    assert [r['engine'] for r in _listing(env)] == ['qwen']
