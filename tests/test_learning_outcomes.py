"""The per-session outcome record (mc/learning_outcomes*.py, mc/learning_score.py)."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from mc import agent_runtime, learning_outcomes as outcomes  # noqa: E402
from mc import learning_outcomes_poll as poll  # noqa: E402
from mc import learning_outcomes_sources as sources  # noqa: E402
from mc import learning_outcomes_store as store  # noqa: E402
from mc import learning_outcomes_transcripts as transcripts  # noqa: E402
from mc import learning_score, off_record  # noqa: E402

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
CSID = '11111111-2222-3333-4444-555555555555'
CSID2 = '66666666-7777-8888-9999-000000000000'


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'ROOT', tmp_path / 'learning')
    registry: dict = {}
    monkeypatch.setattr(off_record, 'snapshot', lambda: registry)
    claude_home = tmp_path / 'claude_projects'
    claude_home.mkdir()
    monkeypatch.setattr(agent_runtime, '_CLAUDE_HOME', claude_home)
    monkeypatch.setattr(agent_runtime, '_CODEX_HOME', tmp_path / 'codex_sessions')
    return registry


def _jsonl(path: Path, rows: list) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
    return path


def _use(ident, name, args, mid, tokens=(100, 10), at='2026-12-17T18:00:00Z'):
    return {'type': 'assistant', 'timestamp': at, 'message': {
        'id': mid, 'usage': {'input_tokens': tokens[0], 'output_tokens': tokens[1]},
        'content': [{'type': 'tool_use', 'id': ident, 'name': name, 'input': args}]}}


def _result(ident, text, error=False, at='2026-12-17T18:00:01Z'):
    return {'type': 'user', 'timestamp': at, 'message': {'content': [
        {'type': 'tool_result', 'tool_use_id': ident, 'is_error': error, 'content': text}]}}


FAILING = [
    _use('t1', 'Bash', {'command': 'pytest'}, 'm1'),
    _result('t1', 'Exit code 1: C:/secret/path/x.py line 12 blew up', True),
    _use('t2', 'Bash', {'command': 'pytest'}, 'm2'),
    _result('t2', 'ok'),
]


# ── transcripts ─────────────────────────────────────────────────────────────

def test_claude_counts_errors_retries_and_tokens_once_across_resumed_files(tmp_path):
    first = _jsonl(tmp_path / 'a.jsonl', FAILING)
    second = _jsonl(tmp_path / 'b.jsonl', FAILING)      # a resume repeats records
    facts = transcripts.read_claude([first, second])
    assert (facts['tool_errors'], facts['retries']) == (1, 1)
    assert (facts['tokens_in'], facts['tokens_out']) == (200, 20)
    assert list(facts['error_signatures'].values()) == [1]
    assert 'secret' not in json.dumps(facts['error_signatures'])


def test_signature_ignores_paths_and_numbers():
    a = transcripts.signature('Bash', 'Exit code 1: /tmp/a/b.py line 12 failed')
    b = transcripts.signature('Bash', 'Exit code 2: /home/x/c.py line 9000 failed')
    assert a == b and a != transcripts.signature('Read', 'Exit code 1: /tmp/a/b.py line 12 failed')


def test_claude_transcript_with_nothing_in_it_is_unknown_not_zero(tmp_path):
    facts = transcripts.read_claude([_jsonl(tmp_path / 'e.jsonl', [{'type': 'summary'}])])
    assert facts['tool_errors'] is None and facts['tokens_in'] is None


def _codex_rows(cwd, sandbox='danger-full-access'):
    def item(ident, status):
        return {'type': 'event_msg', 'timestamp': '2026-12-18T01:00:00Z', 'payload': {
            'type': 'item_completed', 'item': {
                'type': 'CommandExecution', 'id': ident, 'command': ['pytest'],
                'status': status, 'aggregated_output': 'boom 42'}}}
    return [
        {'type': 'session_meta', 'payload': {'cwd': str(cwd)}},
        {'type': 'turn_context', 'payload': {'sandbox_policy': {'type': sandbox}}},
        item('a', 'failed'), item('b', 'completed'),
        {'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {
            'total_token_usage': {'input_tokens': 500, 'output_tokens': 50}}}},
    ]


def test_codex_counts_failed_items_and_marks_a_sandbox(tmp_path):
    facts = transcripts.read_codex(_jsonl(tmp_path / 'r.jsonl', _codex_rows(tmp_path)))
    assert (facts['tool_errors'], facts['retries'], facts['tokens_in']) == (1, 1, 500)
    assert facts['sandboxed'] is False
    boxed = transcripts.read_codex(
        _jsonl(tmp_path / 's.jsonl', _codex_rows(tmp_path, 'workspace-write')))
    assert boxed['sandboxed'] is True


def test_codex_counts_calls_that_never_became_an_item(tmp_path):
    def script(ident, body):
        return {'type': 'response_item', 'payload': {
            'type': 'custom_tool_call_output', 'call_id': ident,
            'output': [{'type': 'input_text', 'text': 'Script failed\nOutput:\n'},
                       {'type': 'input_text', 'text': body}]}}
    rows = _codex_rows(tmp_path) + [
        script('c1', 'Script error:\napply_patch verification failed: no match'),
        script('c2', 'Script error:\nexec_command failed: CreateProcess { message: "Rejected(x)" }'),
        script('c3', 'Script error:\nTypeError: x is undefined'),   # not a tool call
    ]
    facts = transcripts.read_codex(_jsonl(tmp_path / 'r.jsonl', rows))
    assert facts['tool_errors'] == 3


# ── sources ─────────────────────────────────────────────────────────────────

def test_reviews_and_test_runs_that_say_nothing_are_absent(tmp_path):
    assert sources.reviews(tmp_path, 'p') == {}
    assert sources.test_results(tmp_path, 'p') == {}
    assert sources.commit_shas(tmp_path) == {}
    assert sources.landed(str(tmp_path), None) is None
    assert sources.reverted(str(tmp_path), []) is None


def test_a_lost_newest_test_run_leaves_the_end_unknown(tmp_path):
    import hashlib
    folder = tmp_path / 'test_runs' / hashlib.sha256(b'p').hexdigest()
    folder.mkdir(parents=True)

    def run(name, state, at):
        (folder / f'{name}.json').write_text(json.dumps({'snapshot': {
            'owner_session_id': 's1', 'state': state, 'created_at': at}}), encoding='utf-8')

    run('a', 'passed', 1)
    assert sources.test_results(tmp_path, 'p') == {'s1': True}
    run('b', 'lost', 2)
    assert sources.test_results(tmp_path, 'p') == {}


def test_reviews_count_every_send_back(tmp_path):
    branch = 'clayrune/agent/abc'
    path = tmp_path / 'merge_reviews' / 'p.json'
    path.parent.mkdir()
    path.write_text(json.dumps({'records': {
        'one': {'branch': branch, 'verdict': 'changes_requested', 'at': '1'},
        'two': {'branch': branch, 'verdict': 'pass', 'at': '2'}}}), encoding='utf-8')
    assert sources.reviews(tmp_path, 'p')['abc'] == {
        'sent_back': 1, 'verdict': 'pass', 'reason': None}


# ── store and score ─────────────────────────────────────────────────────────

def test_latest_takes_the_newest_line_and_survives_a_half_line():
    store.append('p', {'type': 'session', 'session_id': 's', 'n': 1})
    with open(store.outcomes_path('p'), 'ab') as fh:
        fh.write(b'{"type": "sess')                       # a crash mid-write
    store.append('p', {'type': 'followup', 'session_id': 's', 'reverted': False})
    record, followup = store.latest('p')['s']
    assert record['n'] == 1 and followup['reverted'] is False
    store.append('p', {'type': 'session', 'session_id': 's', 'n': 2})
    record, followup = store.latest('p')['s']
    assert record['n'] == 2 and followup is None
    assert len(store.read('p')) == 3                      # nothing was rewritten


def test_store_refuses_a_path_outside_itself():
    assert store.append('../x', {'type': 'session'}) is False


def test_score_weights_floor_and_unknowns():
    assert learning_score.score({}) == 1.0
    record = {'human_messages': 2, 'retries': 1, 'end_state': 'error', 'sent_back': 1}
    assert learning_score.score(record) == 0.0
    assert learning_score.score({'human_messages': 1}, {'reverted': True}) == 0.35
    cfg = {'learning_score_weights': {'retry': 0.2, 'sent_back': 'nonsense'}}
    assert learning_score.score({'retries': 1, 'sent_back': 1}, config=cfg) == 0.55


# ── the poll ────────────────────────────────────────────────────────────────

class World:
    def __init__(self, tmp_path, flag=True):
        self.tmp = tmp_path
        self.repo = tmp_path / 'repo'
        self.repo.mkdir()
        self.config = {poll.FLAG: flag}
        self.rows: list = []
        self.busy: set = set()
        self.poll = poll.OutcomePoll(
            config=self.config, data_dir=tmp_path / 'data', is_busy=self.busy.__contains__,
            load_projects=lambda: [{'id': 'p', 'project_path': str(self.repo)}],
            load_agent_log=lambda pid: list(self.rows))

    def row(self, sid='s1', hours_ago=7, csid=CSID, **kw):
        at = NOW - timedelta(hours=hours_ago)
        row = {'session_id': sid, 'claude_session_id': csid, 'status': 'completed',
               'ts': at.isoformat(), 'started_at': (at - timedelta(hours=1)).isoformat(),
               'trigger_type': 'manual', 'provider': 'claude', 'character': None}
        row.update(kw)
        self.rows.append(row)
        return row

    def transcript(self, csid=CSID, rows=FAILING):
        return _jsonl(self.tmp / 'claude_projects' / 'any-folder' / f'{csid}.jsonl', rows)

    def records(self):
        return [r for r in store.read('p') if r['type'] == 'session']


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    store.start_counting((NOW - timedelta(days=30)).isoformat())
    w.transcript()
    return w


def test_flag_off_writes_nothing(tmp_path):
    w = World(tmp_path, flag=False)
    w.row()
    assert w.poll.check(NOW) == 0
    assert not store.root().exists()


def test_switching_on_does_not_record_the_past(tmp_path):
    w = World(tmp_path)
    w.row(hours_ago=48)
    w.transcript()
    assert w.poll.check(NOW) == 0


def test_a_quiet_session_is_recorded_once(world):
    world.row(dispatched_by_session_id='boss')
    assert world.poll.check(NOW) == 1
    assert world.poll.check(NOW) == 0
    record, = world.records()
    assert record['end_state'] == 'completed' and record['engine'] == 'claude'
    assert (record['tool_errors'], record['retries'], record['human_messages']) == (1, 1, 0)
    assert record['spawner_session'] == 'boss' and record['agent_type'] == 'default'
    assert record['commits'] is None and record['landed'] is None
    assert record['tests_passed_at_end'] is None and record['sent_back'] is None
    assert record['rules_injected'] == [] and record['rule_arm'] == 'none'
    assert 'secret' not in store.outcomes_path('p').read_text(encoding='utf-8')


def test_ended_at_is_the_last_message_not_the_row_rewrite(world):
    row = world.row()
    world.poll.check(NOW)
    record, = world.records()
    assert record['ended_at'] == '2026-12-17T18:00:01+00:00'
    assert record['activity_at'] == row['ts']


def test_recent_or_running_sessions_wait(world):
    world.row('fresh', hours_ago=5)
    world.row('running')
    world.busy.add('running')
    assert world.poll.check(NOW) == 0


def test_a_revived_session_gets_a_newer_record(world):
    row = world.row(hours_ago=20)
    assert world.poll.check(NOW - timedelta(hours=10)) == 1
    store.record_human_send('p', 's1', (NOW - timedelta(hours=8)).isoformat())
    row['ts'] = (NOW - timedelta(hours=8)).isoformat()
    assert world.poll.check(NOW) == 1
    assert [r['human_messages'] for r in world.records()] == [0, 1]
    assert store.latest('p')['s1'][0]['human_messages'] == 1


def test_a_missing_transcript_is_unknown_not_zero(world):
    world.row(csid=CSID2)
    world.poll.check(NOW)
    record, = world.records()
    assert record['transcript'] == 'missing'
    assert record['tool_errors'] is None and record['tokens_in'] is None


def test_an_engine_without_a_readable_transcript_is_unknown(world):
    world.row(provider='gemini')
    world.poll.check(NOW)
    assert world.records()[0]['transcript'] == 'unsupported'
    assert world.records()[0]['retries'] is None


def test_incognito_and_forgotten_sessions_are_never_recorded(world, _isolated):
    world.row('inc', incognito=True)
    world.row('marked', off_record=True)
    world.row('registered', csid=CSID2)
    _isolated[CSID2] = 'now'
    assert world.poll.check(NOW) == 0
    assert not store.outcomes_path('p').exists()


def test_an_unreadable_off_record_registry_records_nothing(world, monkeypatch):
    monkeypatch.setattr(off_record, 'snapshot', lambda: None)
    world.row()
    assert world.poll.check(NOW) == 0


def test_a_sandboxed_codex_session_is_skipped(world):
    thread = 'abcdef01-thread'
    _jsonl(world.tmp / 'codex_sessions' / '2026' / '12' / '18' / f'rollout-x-{thread}.jsonl',
           _codex_rows(world.repo, 'read-only'))
    world.row(provider='codex', provider_session_id=thread, csid='')
    assert world.poll.check(NOW) == 0


def test_codex_in_a_worktree_of_the_project_is_read(world):
    thread = 'abcdef02-thread'
    _jsonl(world.tmp / 'codex_sessions' / '2026' / '12' / '18' / f'rollout-x-{thread}.jsonl',
           _codex_rows(world.repo / '.clayrune' / 'agents' / 's1'))
    world.row(provider='codex', provider_session_id=thread, csid='')
    assert world.poll.check(NOW) == 1
    assert world.records()[0]['transcript'] == 'read'
    assert world.records()[0]['tool_errors'] == 1


def test_codex_from_another_project_is_not_read(world):
    thread = 'abcdef03-thread'
    _jsonl(world.tmp / 'codex_sessions' / '2026' / '12' / '18' / f'rollout-x-{thread}.jsonl',
           _codex_rows(world.tmp / 'somewhere_else'))
    world.row(provider='codex', provider_session_id=thread, csid='')
    world.poll.check(NOW)
    assert world.records()[0]['transcript'] == 'missing'


def test_a_compressed_codex_rollout_is_read(world):
    zstd = pytest.importorskip('compression.zstd')
    thread = 'abcdef04-thread'
    plain = ''.join(json.dumps(r) + '\n' for r in _codex_rows(world.repo))
    path = world.tmp / 'codex_sessions' / '2026' / '12' / '18' / f'rollout-x-{thread}.jsonl.zst'
    path.parent.mkdir(parents=True)
    path.write_bytes(zstd.compress(plain.encode()))
    world.row(provider='codex', provider_session_id=thread, csid='')
    world.poll.check(NOW)
    assert world.records()[0]['tool_errors'] == 1


def test_followup_is_one_line_after_a_week(world):
    world.row(hours_ago=7)
    world.poll.check(NOW)
    before = store.outcomes_path('p').read_bytes()
    assert world.poll.check(NOW + timedelta(days=6)) == 0
    assert world.poll.check(NOW + timedelta(days=8)) == 1
    assert world.poll.check(NOW + timedelta(days=9)) == 0
    assert store.outcomes_path('p').read_bytes().startswith(before)
    assert store.latest('p')['s1'][1] == {
        'type': 'followup', 'session_id': 's1', 'ids': ['s1', CSID],
        'reverted': None, 'landed': None}


def test_human_messages_unknown_for_a_session_older_than_counting(tmp_path):
    w = World(tmp_path)
    w.transcript()
    store.start_counting((NOW - timedelta(hours=7, minutes=30)).isoformat())
    w.row()                         # started before counting, active after
    w.poll.check(NOW)
    assert w.records()[0]['human_messages'] is None


def test_switching_off_drops_the_counting_stamp(world):
    world.config[poll.FLAG] = False
    world.poll.check(NOW)
    assert store.since() == ''


def test_only_followups_are_counted_as_sends(monkeypatch):
    from mc import project_ledger_user_turn as turn, state
    monkeypatch.setitem(state.CONFIG, poll.FLAG, True)
    turn._count_for_outcomes('p', 's', 1_800_000_000.0, 'dispatch')
    turn._count_for_outcomes('p', 's', 1_800_000_000.0, 'steer')
    assert store.human_sends('p', ['s']) == 1
    monkeypatch.setitem(state.CONFIG, poll.FLAG, False)
    turn._count_for_outcomes('p', 's', 1_800_000_000.0, 'steer')
    assert store.human_sends('p', ['s']) == 1


def test_health_watch_runs_the_pass(tmp_path):
    from types import SimpleNamespace
    from mc import health_watch
    checks = health_watch.build_checks(
        scheduler=SimpleNamespace(_load_schedules=list, _compute_next_run=None), load_agent_log=lambda p: [], config={}, is_role=lambda r: False,
        load_projects=lambda: [], git=None, data_dir=tmp_path)
    assert 'learning-outcomes' in [c['name'] for c in checks]


def test_outcome_files_are_outside_the_project_records():
    assert 'data/learning/' in (REPO_ROOT / '.gitignore').read_text(encoding='utf-8')
    spec = (REPO_ROOT / 'installer' / 'build-macos.spec').read_text(encoding='utf-8')
    assert "'data', 'learning'" not in spec
    assert outcomes.__name__ and 'projects' not in store.root().parts


# ── forget ──────────────────────────────────────────────────────────────────

def test_forget_moves_a_chats_lines_and_undo_puts_them_back(tmp_path):
    store.append('p', {'type': 'session', 'session_id': 'gone', 'ids': ['gone', CSID]})
    store.append('p', {'type': 'session', 'session_id': 'kept', 'ids': ['kept']})
    store.record_human_send('p', 'gone', NOW.isoformat())
    before = store.outcomes_path('p').read_bytes()
    assert store.forget('p', [CSID, 'gone'], tmp_path / 'archive') == 2
    assert [r['session_id'] for r in store.read('p')] == ['kept']
    assert store.human_sends('p', ['gone']) == 0
    assert store.unforget('p', tmp_path / 'archive') == 2
    assert store.human_sends('p', ['gone']) == 1
    assert sorted(store.outcomes_path('p').read_bytes().splitlines()) == sorted(before.splitlines())
    assert store.unforget('p', tmp_path / 'archive') == 0
