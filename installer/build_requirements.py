"""Stop a frozen build whose environment lacks a declared package.

PyInstaller bundles what the build environment has and does not fail on the
rest. The Mac build environment missed psutil and zstandard, which first only
degraded features, then stopped v2.7.1 from starting (2026-12-30).
"""
from __future__ import annotations

from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement

# app.py uses it on Windows only, and it does not build on macOS.
WINDOWS_ONLY = frozenset({'pythonnet'})


def missing(path: Path) -> list[str]:
    """Requirements in `path` for this platform that are absent or too old."""
    out = []
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        line = line.split(' #')[0].strip()
        if not line or line.startswith(('#', '-')):
            continue
        req = Requirement(line)
        if req.name.lower() in WINDOWS_ONLY or (req.marker and not req.marker.evaluate()):
            continue
        try:
            version = metadata.version(req.name)
        except metadata.PackageNotFoundError:
            out.append(f'{line} (not installed)')
            continue
        if not req.specifier.contains(version, prereleases=True):
            out.append(f'{line} (found {version})')
    return out


def check(repo: Path) -> None:
    """Refuse on requirements.txt; only warn on the optional passkey packages."""
    bad = missing(Path(repo) / 'requirements.txt')
    if bad:
        raise SystemExit('Build environment is missing packages from requirements.txt:\n  '
                         + '\n  '.join(bad))
    optional = missing(Path(repo) / 'requirements-passkeys.txt')
    if optional:
        print('WARNING: this build ships without passkeys:\n  ' + '\n  '.join(optional))
