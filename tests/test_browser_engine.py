import os
from types import SimpleNamespace

import pytest

from mc import browser_engine as engine
from mc import browser_paths, browser_profile_policy, state
from mc.blueprints import browser_routes as br


@pytest.fixture
def binaries(tmp_path, monkeypatch):
    chrome, bundled = tmp_path / 'stable', tmp_path / 'bundled'
    chrome.touch()
    bundled.touch()
    monkeypatch.delenv('MC_BROWSER_CHROMIUM', raising=False)
    monkeypatch.setattr(engine, 'installed_chrome', lambda: str(chrome) if chrome.exists() else None)
    monkeypatch.setattr(engine, 'bundled_chromium', lambda: str(bundled) if bundled.exists() else None)
    return chrome, bundled


def test_pane_preference_fallback_and_capture_are_independent(binaries, monkeypatch):
    chrome, bundled = map(str, binaries)
    monkeypatch.delitem(state.CONFIG, engine.PREFER_CHROME, raising=False)
    assert br._find_chromium() == chrome
    assert engine.playwright_executable() == bundled
    monkeypatch.setitem(state.CONFIG, engine.PREFER_CHROME, False)
    assert br._find_chromium() == bundled
    monkeypatch.setenv('MC_BROWSER_CHROMIUM', chrome)
    assert br._find_chromium() == engine.playwright_executable() == chrome
    binaries[0].unlink()
    monkeypatch.setitem(state.CONFIG, engine.PREFER_CHROME, True)
    assert br._find_chromium() == bundled


def test_managed_profile_redirection_skips_chrome_and_blocks_explicit_launch(binaries, monkeypatch):
    chrome, bundled = map(str, binaries)
    monkeypatch.setitem(state.CONFIG, engine.PREFER_CHROME, True)
    monkeypatch.setattr(engine.sys, 'platform', 'win32')
    monkeypatch.setattr(browser_profile_policy, 'forces_path', lambda binary, brand: binary == chrome)
    assert br._find_chromium() == bundled
    monkeypatch.setenv('MC_BROWSER_CHROMIUM', chrome)
    monkeypatch.setattr(br, '_import_ws', object)
    monkeypatch.setattr(br, 'sweep_orphan_profiles', lambda: pytest.fail('launch path entered'))
    session, error = br._launch_browser('test', 'about:blank', ephemeral=True)
    assert session is None
    assert 'policy overrides' in error


def test_windows_policy_reads_the_browser_brand_and_both_hives(monkeypatch):
    queries = []

    class RegistryKey:
        def __init__(self, hive, path):
            self.hive, self.path = hive, path

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    def query(key, name):
        queries.append((key.hive, key.path, name))
        if key.hive == 2 and key.path == r'SOFTWARE\Policies\Google\Chrome':
            return 'managed', 1
        raise FileNotFoundError

    registry = SimpleNamespace(HKEY_LOCAL_MACHINE=1, HKEY_CURRENT_USER=2, KEY_WOW64_64KEY=256,
                               KEY_WOW64_32KEY=512, KEY_QUERY_VALUE=1,
                               OpenKey=lambda hive, path, *_: RegistryKey(hive, path),
                               QueryValueEx=query)
    monkeypatch.setitem(engine.sys.modules, 'winreg', registry)
    assert browser_profile_policy._windows_forces_path(True)
    assert {hive for hive, _, _ in queries} == {1, 2}
    assert not browser_profile_policy._windows_forces_path(False)


def test_port_ownership_requires_the_exact_loopback_listener(monkeypatch):
    import psutil

    connections = [
        SimpleNamespace(status=psutil.CONN_LISTEN, laddr=('192.0.2.1', 9333)),
        SimpleNamespace(status=psutil.CONN_ESTABLISHED, laddr=('127.0.0.1', 9333)),
    ]
    process = SimpleNamespace(net_connections=lambda **kwargs: connections)
    monkeypatch.setattr(psutil, 'Process', lambda pid: process)
    assert not br.browser_processes.owns_debug_port(42, 9333)
    connections.append(SimpleNamespace(status=psutil.CONN_LISTEN, laddr=('127.0.0.1', 9333)))
    assert br.browser_processes.owns_debug_port(42, 9333)


@pytest.mark.parametrize('version,expected', [('Chrome/151.0.0.0', False), ('Chrome/157.0.0.0', False),
                                              ('Chrome/158.0.0.0', True), ('HeadlessChrome/159.0.0.0', True)])
def test_wheel_translation_keeps_picture_distance(version, expected):
    css_deltas = engine.wheel_deltas_use_css_pixels(version)
    assert css_deltas is expected
    [(method, command)] = br._input_commands(
        {'type': 'wheel', 'x': 20, 'y': 30, 'deltaX': 10, 'deltaY': 50},
        page_scale=0.5, wheel_deltas_use_css_pixels=css_deltas)
    assert (method, command['x'], command['y']) == ('Input.dispatchMouseEvent', 40, 60)
    assert (command['deltaX'], command['deltaY']) == ((20, 100) if expected else (10, 50))


@pytest.mark.parametrize('platform,location', [
    ('win32', 'pf/Google/Chrome/Application/chrome.exe'),
    ('win32', 'local/Google/Chrome/Application/chrome.exe'),
    ('darwin', 'home/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),
    ('linux', 'opt/google/chrome/google-chrome'),
])
def test_find_stable_locations(tmp_path, monkeypatch, platform, location):
    binary = tmp_path / location
    binary.parent.mkdir(parents=True)
    binary.touch(mode=0o755)
    monkeypatch.setattr(engine.sys, 'platform', platform)
    monkeypatch.setenv('ProgramFiles', str(tmp_path / 'pf'))
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'local'))
    monkeypatch.delenv('ProgramW6432', raising=False)
    monkeypatch.delenv('ProgramFiles(x86)', raising=False)
    real_path = engine.Path

    def system_path(value):
        if str(value).startswith('/'):
            return tmp_path / str(value).lstrip('/')
        return real_path(value)

    system_path.home = lambda: tmp_path / 'home'
    monkeypatch.setattr(engine, 'Path', system_path)
    assert engine.installed_chrome() == str(binary)


@pytest.mark.parametrize('platform,layout', [
    ('win32', 'chrome-win64/chrome.exe'),
    ('darwin', 'chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'),
    ('linux', 'chrome-linux64/chrome'),
])
def test_playwright_cache_highest_complete_revision(tmp_path, monkeypatch, platform, layout):
    monkeypatch.setattr(engine.sys, 'platform', platform)
    monkeypatch.setenv('PLAYWRIGHT_BROWSERS_PATH', str(tmp_path))
    for revision in (99, 100):
        path = tmp_path / f'chromium-{revision}' / layout
        path.parent.mkdir(parents=True)
        path.touch()
    (tmp_path / 'chromium-101').mkdir()
    assert engine.bundled_chromium() == str(tmp_path / 'chromium-100' / layout)


@pytest.mark.parametrize('platform', ['darwin', 'linux'])
def test_named_profile_remembers_original_engine(tmp_path, binaries, monkeypatch, platform):
    monkeypatch.setattr(engine.sys, 'platform', platform)
    chrome, bundled = map(str, binaries)
    existing = tmp_path / 'existing'
    existing.mkdir()
    (existing / 'Local State').touch()
    new = tmp_path / 'new'
    new_bundled = tmp_path / 'new-bundled'
    assert engine.named_profile_executable(chrome, str(existing), True) == bundled
    assert engine.named_profile_executable(bundled, str(new_bundled), False) == bundled
    assert engine.named_profile_executable(chrome, str(new_bundled), True) == bundled
    assert engine.named_profile_executable(chrome, str(new), True) == chrome
    with pytest.raises(ValueError, match='Enable it or choose another profile'):
        engine.named_profile_executable(bundled, str(new), False)
    monkeypatch.setenv('MC_BROWSER_CHROMIUM', bundled)
    assert engine.named_profile_executable(bundled, str(new), False) == bundled
    monkeypatch.delenv('MC_BROWSER_CHROMIUM')
    binaries[0].unlink()
    with pytest.raises(ValueError, match='requires Google Chrome'):
        engine.named_profile_executable(bundled, str(new), True)


def test_windows_named_profile_can_follow_the_engine_switch(tmp_path, binaries, monkeypatch):
    monkeypatch.setattr(engine.sys, 'platform', 'win32')
    chrome, bundled = map(str, binaries)
    profile = tmp_path / 'saved'
    profile.mkdir()
    (profile / 'Local State').touch()
    assert engine.named_profile_executable(chrome, str(profile), True) == chrome
    assert engine.named_profile_executable(bundled, str(profile), False) == bundled
    assert list(profile.iterdir()) == [profile / 'Local State']


def test_pane_paths_reject_root_nested_siblings_and_links(tmp_path):
    root = tmp_path / 'pane_profiles'
    root.mkdir()
    everyday = tmp_path / 'Google Chrome User Data'
    everyday.mkdir()
    assert br.is_profile_child(str(root / 'test'), str(root))
    for path in (root, root / 'test' / 'nested', everyday, str(root) + '_other/test'):
        assert not br.is_profile_child(str(path), str(root))
    link = root / 'linked'
    try:
        os.symlink(everyday, link, target_is_directory=True)
    except OSError as e:
        pytest.skip(f'directory symlinks unavailable: {e}')
    assert not br.is_profile_child(str(link), str(root))
    assert not br.is_profile_child(str(link / 'test'), str(link))


def test_relative_instance_data_dir_still_yields_an_absolute_profile_root(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('MC_DATA_DIR', 'instance')
    assert browser_paths.browser_home() == str(tmp_path / 'instance' / '.clayrune')
