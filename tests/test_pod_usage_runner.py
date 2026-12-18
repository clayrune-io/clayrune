"""The pod runner publishes only explicit status-line observations."""

import importlib.util
import io
import json
import time
from pathlib import Path

from mc import claude_usage_source as usage, state


_spec = importlib.util.spec_from_file_location(
    'pod_usage_runner',
    Path(__file__).resolve().parents[1] / 'tools/pod-usage-runner/pod_usage_runner.py',
)
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)


def test_status_line_round_trips_through_runner_document(monkeypatch, tmp_path):
    now = int(time.time())
    path = tmp_path / 'claude-usage.json'
    input_data = {'cwd': 'private directory', 'rate_limits': {
        'five_hour': {'used_percentage': 0, 'resets_at': now + 60, 'extra': 'drop'},
        'seven_day': {'used_percentage': 61.2, 'resets_at': now + 86400},
        'spend_limit': {'used_percentage': 90, 'resets_at': now + 60},
    }}
    monkeypatch.setattr(runner.sys, 'stdin', io.StringIO(json.dumps(input_data)))
    assert runner.main(['--out', str(path)]) == 0
    pub = json.loads(path.read_text(encoding='utf-8'))
    assert set(pub) == {'source', 'sampled_at', 'rate_limits'}
    assert set(pub['rate_limits']) == {'five_hour', 'seven_day'}
    assert set(pub['rate_limits']['five_hour']) == {'used_percentage', 'resets_at'}
    monkeypatch.setitem(state.CONFIG, 'claude_usage_source', 'runner')
    monkeypatch.setitem(state.CONFIG, 'claude_usage_runner_doc', str(path))
    monkeypatch.setattr(usage, '_runner_cache', ('', 0, {}))
    limits = usage.read_usage_limits()
    assert limits['five_hour']['utilization'] == 0
    assert limits['seven_day']['utilization'] == 61.2
    assert limits['seven_day']['source'] == 'claude_statusline'
    assert limits['seven_day']['sampled_at'] == pub['sampled_at']
    runner.write_atomic(path, runner.build_document({}))
    assert usage.read_usage_limits(refresh=True) is None


def test_runner_rejects_stale_future_and_legacy_documents(monkeypatch, tmp_path):
    from datetime import datetime, timezone

    now = int(time.time())
    path = tmp_path / 'usage.json'
    monkeypatch.setitem(state.CONFIG, 'claude_usage_source', 'runner')
    monkeypatch.setitem(state.CONFIG, 'claude_usage_runner_doc', str(path))
    monkeypatch.setattr(usage, '_runner_cache', ('', 0, {}))
    document = runner.build_document({'rate_limits': {
        'seven_day': {'used_percentage': 50, 'resets_at': now + 86400},
    }})
    for when in (now - 901, now + 60):
        document['sampled_at'] = datetime.fromtimestamp(when, timezone.utc).isoformat()
        runner.write_atomic(path, document)
        assert usage.read_usage_limits(refresh=True) is None
    runner.write_atomic(path, {'sampled_at': datetime.now(timezone.utc).isoformat(),
                               'seven_day': {'utilization': 88}})
    assert usage.read_usage_limits(refresh=True) is None
