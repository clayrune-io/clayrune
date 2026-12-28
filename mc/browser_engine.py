"""Engine discovery for browser panes and the existing Playwright consumers."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from mc import browser_profile_policy

PREFER_CHROME = 'browser_pane_prefer_chrome'
_STABLE_MAC = 'Google Chrome.app/Contents/MacOS/Google Chrome'
_ENGINE_FILE = '.clayrune-engine'


def executable_override() -> str | None:
    path = os.environ.get('MC_BROWSER_CHROMIUM')
    return path if path and os.path.isfile(path) else None


def installed_chrome() -> str | None:
    """Look for Google Chrome Stable in its supported desktop install paths."""
    if sys.platform == 'win32':
        candidates = [Path(root) / 'Google/Chrome/Application/chrome.exe'
                      for name in ('ProgramFiles', 'ProgramW6432', 'ProgramFiles(x86)', 'LOCALAPPDATA')
                      if (root := os.environ.get(name))]
    elif sys.platform == 'darwin':
        candidates = [Path('/Applications') / _STABLE_MAC,
                      Path.home() / 'Applications' / _STABLE_MAC]
    elif sys.platform == 'linux':
        candidates = [Path('/usr/bin/google-chrome-stable'), Path('/opt/google/chrome/google-chrome')]
    else:
        return None
    return next((str(path) for path in candidates if path.is_file() and os.access(path, os.X_OK)), None)


def bundled_chromium() -> str | None:
    """Find Playwright's highest installed revision of the full browser."""
    if sys.platform == 'win32':
        cache = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData/Local')
        layouts = ('chrome-win64/chrome.exe', 'chrome-win/chrome.exe')
    elif sys.platform == 'darwin':
        cache = Path.home() / 'Library/Caches'
        layouts = ('chrome-mac-*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing',
                   'chrome-mac/Chromium.app/Contents/MacOS/Chromium')
    else:
        cache = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache')
        layouts = ('chrome-linux64/chrome', 'chrome-linux/chrome')
    configured = os.environ.get('PLAYWRIGHT_BROWSERS_PATH')
    root = Path(configured).expanduser() if configured and configured != '0' else cache / 'ms-playwright'
    revisions = [p for p in root.glob('chromium-*') if p.name.removeprefix('chromium-').isdigit()]
    for revision in sorted(revisions, key=lambda p: int(p.name.removeprefix('chromium-')), reverse=True):
        for layout in layouts:
            for binary in revision.glob(layout):
                if binary.is_file():
                    return str(binary)
    return None


def playwright_executable() -> str | None:
    """Studio capture uses the Playwright engine unless explicitly overridden."""
    return executable_override() or bundled_chromium()


def pane_executable(prefer_chrome: bool) -> str | None:
    override = executable_override()
    if override:
        return override
    chrome = installed_chrome() if prefer_chrome else None
    if chrome and not browser_profile_policy.forces_path(chrome, True):
        return chrome
    return bundled_chromium()


def profile_redirected(binary: str) -> bool:
    if sys.platform not in ('darwin', 'win32'):
        return False
    path = Path(binary).resolve()
    chrome = installed_chrome()
    if chrome and path == Path(chrome).resolve():
        return browser_profile_policy.forces_path(binary, True)
    chromium = bundled_chromium()
    if chromium and path == Path(chromium).resolve():
        return browser_profile_policy.forces_path(binary, False)
    return browser_profile_policy.forces_path(binary, None)


def wheel_deltas_use_css_pixels(product: str | None) -> bool:
    """Chromium M158 includes the CDP CSS wheel delta fix (crbug.com/537425486)."""
    major = (product or '').partition('/')[2].partition('.')[0]
    return major.isdecimal() and int(major) >= 158


def named_profile_executable(preferred: str, profile_dir: str, prefer_chrome: bool) -> str:
    """Keep macOS/Linux named profiles on their original cookie-key backend.

    Older profiles predate the engine record and used Playwright by default.
    An explicit executable override takes precedence and never rewrites an
    existing record. Windows profiles can move between the two engines.
    """
    if sys.platform not in ('darwin', 'linux'):
        return preferred
    profile = Path(profile_dir)
    marker = profile / _ENGINE_FILE
    override = executable_override()
    chrome = installed_chrome()
    try:
        engine = marker.read_text(encoding='ascii').strip()
    except FileNotFoundError:
        if profile.is_dir() and any(profile.iterdir()):
            # Leave the implicit legacy binding in place, including on an
            # explicitly overridden launch.
            engine = 'bundled'
        else:
            if chrome and Path(chrome).resolve() == Path(preferred).resolve():
                engine = 'chrome'
            else:
                engine = 'override' if override else 'bundled'
            profile.mkdir(parents=True, exist_ok=True)
            try:
                with marker.open('x', encoding='ascii') as stream:
                    stream.write(engine + '\n')
            except FileExistsError:
                engine = marker.read_text(encoding='ascii').strip()
            else:
                return preferred
    if override:
        return override
    if engine == 'bundled':
        binary = bundled_chromium()
        if binary:
            return binary
        raise ValueError('this saved profile requires Playwright Chromium, which is unavailable')
    if engine == 'chrome':
        if not prefer_chrome:
            raise ValueError('this saved profile requires Google Chrome. Enable it or choose another profile')
        if chrome:
            return chrome
        raise ValueError('this saved profile requires Google Chrome, which is unavailable')
    if engine == 'override':
        raise ValueError('this saved profile requires its MC_BROWSER_CHROMIUM override')
    raise ValueError('the saved profile has an invalid browser engine record')
