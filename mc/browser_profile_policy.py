"""Detect OS policies that take precedence over Chromium's user-data-dir."""
from __future__ import annotations

import ctypes
import plistlib
import sys
from pathlib import Path


def _windows_forces_path(google_chrome: bool | None) -> bool:
    import winreg

    paths = []
    if google_chrome is not False:
        paths.append(r'SOFTWARE\Policies\Google\Chrome')
    if google_chrome is not True:
        paths.append(r'SOFTWARE\Policies\Chromium')
    for path in paths:
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(hive, path, 0, winreg.KEY_QUERY_VALUE | view) as key:
                        value, _ = winreg.QueryValueEx(key, 'UserDataDir')
                except FileNotFoundError:
                    continue
                if isinstance(value, str) and value:
                    return True
    return False


def _mac_forces_path(binary: str, google_chrome: bool | None) -> bool:
    domains = ['com.google.Chrome'] if google_chrome is not False else []
    if google_chrome is not True:
        info = Path(binary).resolve().parent.parent / 'Info.plist'
        try:
            with info.open('rb') as stream:
                domain = plistlib.load(stream).get('CFBundleIdentifier')
        except FileNotFoundError:
            domain = None
        if isinstance(domain, str) and domain not in domains:
            domains.append(domain)
    core = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    create = core.CFStringCreateWithCString
    create.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    create.restype = ctypes.c_void_p
    forced = core.CFPreferencesAppValueIsForced
    forced.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    forced.restype = ctypes.c_ubyte
    release = core.CFRelease
    release.argtypes = [ctypes.c_void_p]
    release.restype = None
    key = create(None, b'UserDataDir', 0x08000100)  # kCFStringEncodingUTF8
    if not key:
        return True
    try:
        for domain in domains:
            app = create(None, domain.encode(), 0x08000100)
            if not app:
                return True
            try:
                if forced(key, app):
                    return True
            finally:
                release(app)
    finally:
        release(key)
    return False


def forces_path(binary: str, google_chrome: bool | None) -> bool:
    """Refuse a browser whose policy can redirect it into another profile.

    Google Chrome and Chrome for Testing use separate Windows policy roots.
    For a custom executable with unknown branding, check both roots.
    """
    try:
        if sys.platform == 'win32':
            return _windows_forces_path(google_chrome)
        if sys.platform == 'darwin':
            return _mac_forces_path(binary, google_chrome)
    except (OSError, ValueError) as e:
        print(f'[browser] could not verify browser profile policy: {e}', flush=True)
        return True
    return False
