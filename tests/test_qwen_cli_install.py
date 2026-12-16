"""MC-1102: temporary Qwen layouts; no real installer or network calls."""
import importlib.util
import io
import json
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest

from mc import cli_install, cli_update, qwen_github_fallback, qwen_cli_install as qwen


@pytest.fixture
def layout(tmp_path, monkeypatch):
    for key in tuple(qwen.os.environ):
        if key.startswith('QWEN_INSTALL_'):
            monkeypatch.delenv(key)
    home = tmp_path / 'home'
    monkeypatch.setattr(Path, 'home', lambda: home)
    monkeypatch.setenv('LOCALAPPDATA', str(home / 'AppData' / 'Local'))

    def create(platform, *, manifest=None):
        root = home / 'AppData' / 'Local' / 'qwen-code' if platform == 'win32' else home / '.local'
        lib = root / 'qwen-code' if platform == 'win32' else root / 'lib' / 'qwen-code'
        filename = 'qwen.cmd' if platform == 'win32' else 'qwen'
        wrapper, inner = root / 'bin' / filename, lib / 'bin' / filename
        wrapper.parent.mkdir(parents=True, exist_ok=True)
        inner.parent.mkdir(parents=True, exist_ok=True)
        wrapper.write_text('test wrapper', encoding='utf-8')
        inner.write_text('test runtime launcher', encoding='utf-8')
        (lib / 'manifest.json').write_text(json.dumps(manifest if manifest is not None else {
            'name': '@qwen-code/qwen-code', 'version': '0.23.4', 'runtime': 'node',
        }), encoding='utf-8')
        return wrapper, inner
    return create


@pytest.mark.parametrize('platform', ['win32', 'darwin', 'linux'])
@pytest.mark.parametrize('inner', [False, True])
def test_shared_detector_and_command_recognise_official_layout(layout, platform, inner):
    binary = layout(platform)[int(inner)]
    method = 'standalone-windows' if platform == 'win32' else 'standalone'
    assert cli_install.install_method(binary, platform, 'qwen') == method
    assert cli_install.update_command('qwen', binary, platform) == qwen.UPDATE_COMMANDS[method]


@pytest.mark.parametrize('content', ['{}', '[]', 'null', '{broken',
                                      '{"name":"another-package"}', None])
def test_missing_wrong_or_corrupt_manifest_stays_unknown(layout, content):
    wrapper, inner = layout('linux')
    manifest = inner.parent.parent / 'manifest.json'
    if content is None:
        manifest.unlink()
    else:
        manifest.write_text(content, encoding='utf-8')
    assert cli_install.install_method(wrapper, 'linux', 'qwen') == ''
    assert cli_install.update_command('qwen', wrapper, 'linux') is None


def test_npm_install_keeps_npm_and_codex_layout_is_not_qwen(layout):
    layout('linux')
    assert cli_install.update_command('qwen', '/x/node_modules/@qwen-code/qwen-code/bin/qwen', 'linux') == (
        'npm install -g @qwen-code/qwen-code@latest')
    assert cli_install.update_command('qwen', '/x/.codex/packages/standalone/bin/qwen', 'linux') is None
    assert cli_install.update_command('qwen', '/x/bin/qwen', 'linux') is None


def test_configured_custom_root_is_recognised_but_other_copy_is_not(layout, tmp_path, monkeypatch):
    wrapper, inner = layout('linux')
    custom = tmp_path / 'custom'
    custom_lib = custom / 'lib' / 'qwen-code'
    custom_lib.mkdir(parents=True)
    (custom_lib / 'manifest.json').write_text('{"name":"@qwen-code/qwen-code"}')
    assert cli_install.update_command('qwen', custom / 'bin' / 'qwen', 'linux') is None
    monkeypatch.setenv('QWEN_INSTALL_ROOT', str(custom))
    assert cli_install.install_method(custom / 'bin' / 'qwen', 'linux', 'qwen') == 'standalone'
    assert cli_install.update_command('qwen', wrapper, 'linux') is None


@pytest.fixture
def cvc():
    path = Path(__file__).resolve().parent.parent / 'tools' / 'cli-version-check.py'
    spec = importlib.util.spec_from_file_location('cvc_qwen', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize('platform', ['win32', 'darwin', 'linux'])
def test_tool_and_server_select_same_noninteractive_standalone_argv(layout, cvc, platform, monkeypatch):
    binary = layout(platform)[0]
    monkeypatch.setattr(cvc, '_install_method',
                        lambda p, name: cli_install.install_method(p, platform, name))
    cli = next(c for c in cvc.CLIS if c.name == 'qwen')
    argv, method = cvc.update_argv(cli, binary)
    assert argv == qwen.update_argv(method)
    command = cli_install.update_command('qwen', binary, platform)
    monkeypatch.setattr(cli_update.shutil, 'which', lambda n: n)
    server_argv, _, reason = cli_update.build_argv('qwen', binary, command, platform)
    assert not reason and server_argv == argv
    assert 'standalone' in argv[-1] and 'npm' not in argv[-1]
    if platform == 'win32':
        assert '-NonInteractive' in argv and '-NoProfile' in argv
    else:
        assert 'pipefail' in argv[-1] and '--method standalone' in argv[-1]


def test_tool_qwen_npm_and_unknown(cvc):
    cli = next(c for c in cvc.CLIS if c.name == 'qwen')
    assert cvc.update_argv(cli, '/x/node_modules/@qwen-code/qwen-code/bin/qwen') == (cli.update_cmd, 'npm')
    assert cvc.update_argv(cli, '/x/unknown/qwen') == (None, '')


@pytest.mark.parametrize('known', [True, False])
def test_tool_mocked_apply_never_falls_back_to_npm(layout, cvc, monkeypatch, known):
    path = layout('win32')[0] if known else Path('/unknown/qwen')
    monkeypatch.setattr(cvc, '_install_method',
                        lambda p, name: cli_install.install_method(p, 'win32', name))
    versions = iter(['0.23.4', '0.25.2'])
    monkeypatch.setattr(cvc, 'installed_version', lambda n: (next(versions), str(path)))
    monkeypatch.setattr(cvc, 'latest_version', lambda pkg: '0.25.2')
    monkeypatch.setattr(cvc, 'shadow_check', lambda *a: [])
    monkeypatch.setattr(cvc, '_npm_prefix', lambda: pytest.fail('standalone must not probe npm prefix'))
    monkeypatch.setattr(cvc.shutil, 'which', lambda n: n)
    calls = []
    monkeypatch.setattr(cvc, '_run', lambda argv, **kw: (calls.append(argv) or 0, 'stubbed'))
    cli = next(c for c in cvc.CLIS if c.name == 'qwen')
    row = cvc.check_one(cli, apply_updates=True)
    if known:
        assert row['updated'] and calls == [qwen.update_argv('standalone-windows')]
    else:
        assert not row['updated'] and calls == []
        assert 'not guessing' in row['update_skipped']


@pytest.mark.parametrize('current,latest,expected', [
    ('0.23.4', '0.25.2', True), ('0.25.2', '0.25.2', False),
    ('0.26.0', '0.25.2', False), ('bad', '0.25.2', False), ('0.23.4', None, False),
])
def test_health_exposes_button_only_for_known_newer_registry_version(layout, monkeypatch, current, latest, expected):
    from mc import agent_runtime
    binary = layout(cli_install.sys.platform)[0]
    rt = agent_runtime.QwenRuntime()
    monkeypatch.setattr(rt, 'resolve_binary', lambda: binary)
    monkeypatch.setattr(rt, '_qwen_auth_state', lambda: ('ok', 'test'))
    monkeypatch.setattr(agent_runtime.subprocess, 'run',
                        lambda *a, **kw: SimpleNamespace(stdout=current, stderr='', returncode=0))
    monkeypatch.setattr(cli_update, 'provider_summary', lambda n: {'latest': latest})
    health = rt.health_check()
    assert bool(health.update_hint) == expected
    assert bool(health.update_reason) == expected


def test_unknown_install_reports_newer_version_without_button(monkeypatch):
    monkeypatch.setattr(cli_update, 'provider_summary', lambda n: {'latest': '0.25.2'})
    hint, reason = qwen.update_advice('0.23.4', '/unknown/qwen')
    assert hint == '' and '0.25.2' in reason


def test_server_in_use_probe_covers_bundled_node_not_shared_wrapper_dir(layout):
    wrapper, inner = layout(cli_install.sys.platform)
    node = inner.parent.parent / 'node' / 'node.exe'
    processes = [{'pid': 1234, 'name': 'node.exe', 'exe': str(node)},
                 {'pid': 4567, 'name': 'unrelated.exe', 'exe': str(wrapper.parent / 'unrelated.exe')}]
    users, error = cli_update.os_users('qwen', wrapper, lambda: processes)
    assert not error and users == ['pid 1234 (node.exe)']


@pytest.fixture
def guarded_qwen(layout, monkeypatch):
    def run_check(*, platform='win32', npm_latest='0.30.3', aliyun_rc=1,
                  aliyun_after='0.30.2', github_after='0.30.3', download_error=None,
                  npm_install=False, in_use=False):
        binary = (Path('/test/node_modules/@qwen-code/qwen-code/bin/qwen')
                  if npm_install else layout(platform)[0])
        version = '0.30.2'
        calls = SimpleNamespace(downloads=[], aliyun=[], github=[])
        monkeypatch.setattr(cli_update.shutil, 'which', lambda name: name)
        monkeypatch.setenv('QWEN_INSTALL_VERSION', 'latest')
        monkeypatch.setenv('QWEN_INSTALL_BASE_URL', 'https://other.invalid')
        monkeypatch.setenv('QWEN_INSTALL_ARCHIVE', 'custom.tar.gz')
        monkeypatch.setenv('QWEN_INSTALL_GITHUB_REPO', 'other/fork')

        def download(url, timeout):
            calls.downloads.append(url)
            if download_error:
                raise urllib.error.URLError(download_error)
            return io.BytesIO(b'line one\r\nline two\n')

        def run(argv, timeout, env=None, *, cwd=None):
            nonlocal version
            if argv == [str(binary), '--version']:
                return 0, version
            if argv == ['npm', 'view', '@qwen-code/qwen-code', 'version']:
                return 0, npm_latest
            if cwd is None:
                calls.aliyun.append(argv)
                version = aliyun_after
                return aliyun_rc, 'Aliyun stub'
            # Read the staged installer while its private directory still exists.
            script = Path(cwd) / argv[-1][2:]
            calls.github.append((argv, env, script.read_bytes(), script))
            version = github_after
            return 0, 'GitHub stub'

        monkeypatch.setattr(qwen_github_fallback.urllib.request, 'urlopen', download)
        row = cli_update.check_one('qwen', binary, now=1_790_000_000, platform=platform,
                                   in_use_fn=lambda _: ['Qwen session'] if in_use else [],
                                   list_fn=lambda: [], run_fn=run)
        return row, calls

    return run_check


@pytest.mark.parametrize('aliyun_rc', [1, 0], ids=['failed', 'no-change'])
@pytest.mark.parametrize('platform,filename,argv_prefix,expected_body', [
    ('win32', 'install-qwen-standalone.bat', ['cmd.exe', '/d', '/v:off', '/c'],
     b'line one\r\nline two\r\n'),
    ('linux', 'install-qwen-standalone.sh', ['bash'], b'line one\r\nline two\n'),
])
def test_guarded_qwen_fallback_uses_one_pinned_installer(
        guarded_qwen, aliyun_rc, platform, filename, argv_prefix, expected_body):
    row, calls = guarded_qwen(platform=platform, aliyun_rc=aliyun_rc)
    assert row['status'] == 'updated'
    assert row['installed_after'] == '0.30.3'
    assert row['update_method'] == 'github_fallback'
    method = 'standalone-windows' if platform == 'win32' else 'standalone'
    assert calls.aliyun == [qwen.update_argv(method)]
    assert calls.downloads == [f'https://raw.githubusercontent.com/QwenLM/qwen-code/v0.30.3/'
                               f'scripts/installation/{filename}']
    (argv, env, body, script), = calls.github
    relative_path = '.\\' if platform == 'win32' else './'
    assert argv == [*argv_prefix, relative_path + filename]
    assert env['QWEN_INSTALL_METHOD'] == 'standalone'
    assert env['QWEN_INSTALL_MIRROR'] == 'github'
    assert env['QWEN_INSTALL_VERSION'] == 'v0.30.3'
    assert env['QWEN_INSTALL_GITHUB_REPO'] == 'QwenLM/qwen-code'
    assert 'QWEN_INSTALL_BASE_URL' not in env and 'QWEN_INSTALL_ARCHIVE' not in env
    assert body == expected_body
    assert not script.parent.exists()


@pytest.mark.parametrize('options,expected', [
    ({'npm_latest': '0.30.2'}, 'up_to_date'),
    ({'npm_latest': '0.30.1'}, 'up_to_date'),
    ({'npm_latest': '0.30.3-preview'}, 'latest_unknown'),
    ({'npm_latest': '0.30.3&echo local'}, 'latest_unknown'),
    ({'aliyun_after': '0.30.3'}, 'update_failed'),
    ({'aliyun_rc': 0, 'aliyun_after': '0.30.3'}, 'updated'),
    ({'npm_install': True}, 'update_failed'),
    ({'in_use': True}, 'skipped_in_use'),
])
def test_guarded_qwen_fallback_skips_ineligible_updates(guarded_qwen, options, expected):
    row, calls = guarded_qwen(**options)
    assert row['status'] == expected
    assert 'update_method' not in row
    assert calls.downloads == [] and calls.github == []


def test_guarded_qwen_fallback_reports_download_failure_without_retry(guarded_qwen):
    row, calls = guarded_qwen(download_error='stub connection reset')
    assert row['status'] == 'update_failed'
    assert row['update_method'] == 'github_fallback'
    assert 'stub connection reset' in row['detail']
    assert len(calls.downloads) == 1 and calls.github == []


@pytest.mark.parametrize('github_after,status', [('0.30.2', 'update_no_change'),
                                                ('0.30.4', 'update_failed')])
def test_guarded_qwen_fallback_checks_original_launcher(guarded_qwen, github_after, status):
    row, calls = guarded_qwen(github_after=github_after)
    assert row['status'] == status
    assert row['installed_after'] == github_after
    assert len(calls.github) == 1


def test_github_fallback_rejects_malformed_version_before_download(monkeypatch):
    monkeypatch.setattr(qwen_github_fallback.urllib.request, 'urlopen',
                        lambda *a, **k: pytest.fail('unexpected download'))
    rc, detail = qwen_github_fallback.install(
        '0.30.3\n', platform='win32', env={}, timeout=600,
        run_fn=lambda *a, **k: pytest.fail('unexpected subprocess'))
    assert rc != 0 and 'numeric Qwen release version' in detail


def test_guarded_qwen_fallback_tolerates_npm_warning_lines(guarded_qwen):
    # _run merges stderr into stdout, so npm warnings precede the version line.
    row, calls = guarded_qwen(npm_latest='npm warn config ignoring something\n0.30.3\n')
    assert row['latest'] == '0.30.3'
    assert row['status'] == 'updated'
    assert row['update_method'] == 'github_fallback'
    assert len(calls.github) == 1
