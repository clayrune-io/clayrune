"""A pane's sound plays on the host, so an agent's throwaway pane must be silent (MC-1315)."""
import pytest

from mc.blueprints import browser_routes as br
from tests.test_browser_display_flags import _stub_launch_deps, profiles  # noqa: F401


@pytest.mark.parametrize('kwargs, muted', [
    ({}, True),
    ({'ephemeral': True}, True),
    ({'profile': 'main'}, False),
])
def test_only_throwaway_panes_are_muted(profiles, monkeypatch, kwargs, muted):  # noqa: F811
    captured = _stub_launch_deps(monkeypatch, profiles)
    _, err = br._launch_browser('proj', 'https://example.com', **kwargs)
    assert err is None
    assert ('--mute-audio' in captured['args']) is muted
