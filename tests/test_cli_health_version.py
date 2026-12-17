from types import SimpleNamespace

from mc import cli_health_version


def test_versions_reuse_probe_until_replaced_expired_or_refreshed(tmp_path, monkeypatch):
    binary = tmp_path / 'fake-cli'
    binary.write_text('release one', encoding='utf-8')
    clock = [0]
    probes = []

    def probe(command, **kwargs):
        probes.append(command)
        return SimpleNamespace(stdout=f'{len(probes)}.0\n', stderr='', returncode=0)

    monkeypatch.setattr(cli_health_version, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(cli_health_version.subprocess, 'run', probe)

    def version():
        return cli_health_version.read_version([str(binary), '--version'], binary,
                                               timeout=10, creationflags=0, startupinfo=None)

    assert version() == version() == '1.0'
    binary.write_text('release two with a different size', encoding='utf-8')
    assert version() == version() == '2.0'
    clock[0] += 61
    assert version() == '3.0'
    cli_health_version.clear()
    assert version() == '4.0'


def test_failed_probes_are_retried(tmp_path, monkeypatch):
    binary = tmp_path / 'fake-cli'
    binary.touch()
    results = iter([SimpleNamespace(stdout='', stderr='unavailable', returncode=1),
                    SimpleNamespace(stdout='2.0', stderr='', returncode=0)])
    monkeypatch.setattr(cli_health_version.subprocess, 'run', lambda *_a, **_kw: next(results))
    command = [str(binary), '--version']
    options = dict(timeout=10, creationflags=0, startupinfo=None)
    assert cli_health_version.read_version(command, binary, **options) == 'unavailable'
    assert cli_health_version.read_version(command, binary, **options) == '2.0'
    assert cli_health_version.read_version(command, binary, **options) == '2.0'
