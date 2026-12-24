"""Two Floor figures from the real server builder: one rerouted, one not."""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from mc import engine_pace  # noqa: E402
from mc.blueprints import floor_routes  # noqa: E402

NOW = datetime(2026, 1, 5, tzinfo=timezone.utc)
asked = {'scope': 'global', 'name': 'builder', 'agent_name': 'Tobin', 'engine': {'provider': 'claude'}}
alternate = {'scope': 'global', 'name': 'alternate', 'agent_name': 'Sol_Tobin'}
# The longer of the two real reason sentences, so wrapping is what gets checked.
_, reason = engine_pace.decide(
    asked, {'claude': {'utilization': 60, 'resets_at': (NOW + timedelta(days=4)).isoformat()}},
    NOW, {'engine_pace_alternates': {'global:builder': 'global:alternate'}})


def figure(sid, character, **extra):
    session = dict({'session_id': sid, 'status': 'idle', 'provider': 'codex',
                    'character': character, 'task': 'Build the ticket'}, **extra)
    return floor_routes._figure(session)


record = {'from': 'global:builder', 'from_name': 'Tobin', 'to': 'global:alternate',
          'to_name': 'Sol_Tobin', 'reason': reason}
print(json.dumps([figure('rerouted', alternate, pace_route=record), figure('normal', asked)]))
