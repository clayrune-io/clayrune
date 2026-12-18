"""UTF-8 stdio for every process an agent's commands run in.

On Windows a Python whose stdout is a pipe writes cp1252, so printing an arrow
or most non-Latin text raises "'charmap' codec can't encode character".

PYTHONIOENCODING only, never PYTHONUTF8: that one also changes the default
encoding of `open()`, and so what agents' scripts read from and write to disk.
"""
from __future__ import annotations

import os
from typing import Dict, Mapping, Optional


def with_utf8_stdio(env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """A copy of `env` (None: the server's environ) with PYTHONIOENCODING=utf-8,
    keeping a value the caller already set."""
    out = dict(os.environ if env is None else env)
    out.setdefault('PYTHONIOENCODING', 'utf-8')
    return out
