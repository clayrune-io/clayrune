"""Run Qwen's standalone installer from a specific GitHub release (MC-1227)."""
from __future__ import annotations

import http.client
import os
import re
import shutil
import tempfile
import urllib.request
from pathlib import Path
from typing import Callable


def is_release_version(version: str) -> bool:
    return re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', version) is not None


def install(version: str, *, platform: str, env: dict[str, str] | None,
            timeout: int, run_fn: Callable[..., tuple[int, str]]) -> tuple[int, str]:
    """Download and run one installer, letting it verify the release archive."""
    if not is_release_version(version):
        return 1, 'GitHub fallback requires a numeric Qwen release version'

    windows = platform == 'win32'
    suffix = 'bat' if windows else 'sh'
    filename = f'install-qwen-standalone.{suffix}'
    tag = f'v{version}'
    url = f'https://raw.githubusercontent.com/QwenLM/qwen-code/{tag}/scripts/installation/{filename}'
    interpreter = shutil.which('cmd.exe' if windows else 'bash')
    if not interpreter:
        return 1, f'GitHub fallback could not find an interpreter for {filename}'

    installer_env = dict(os.environ if env is None else env)
    installer_env.update(QWEN_INSTALL_METHOD='standalone', QWEN_INSTALL_MIRROR='github',
                         QWEN_INSTALL_VERSION=tag, QWEN_INSTALL_GITHUB_REPO='QwenLM/qwen-code')
    # A custom source would take precedence over the pinned GitHub archive.
    for key in ('QWEN_INSTALL_ARCHIVE', 'QWEN_INSTALL_BASE_URL'):
        installer_env.pop(key, None)
    # Keep directory overrides anchored to the same working directory as Aliyun.
    for key in ('QWEN_INSTALL_ROOT', 'QWEN_INSTALL_BIN_DIR', 'QWEN_INSTALL_LIB_DIR',
                'QWEN_INSTALL_LIB_PARENT'):
        if installer_env.get(key):
            installer_env[key] = os.path.abspath(installer_env[key])

    try:
        with tempfile.TemporaryDirectory(prefix='qwen-github-') as folder:
            with urllib.request.urlopen(url, timeout=30) as response:
                body = response.read()
            if windows:
                # cmd misparses the upstream LF-only batch file.
                body = body.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
            (Path(folder) / filename).write_bytes(body)
            # A fixed relative path keeps the temp directory out of cmd's parser.
            argv = ([interpreter, '/d', '/v:off', '/c', f'.\\{filename}'] if windows
                    else [interpreter, f'./{filename}'])
            rc, output = run_fn(argv, timeout, installer_env, cwd=folder)
            return rc, output or f'GitHub fallback installer exited {rc}'
    except (OSError, http.client.HTTPException) as exc:
        return 1, f'GitHub fallback for {tag} failed: {type(exc).__name__}: {exc}'
