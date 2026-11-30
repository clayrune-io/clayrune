"""No runtime's MODEL_CHOICES may offer a model id the vendor has retired.

OpenAI gpt-5 shuts down 2026-12-11; Google AI Studio auto-routes every
gemini-2.5-pro request to a Flash model from 2026-12-01.
"""
from __future__ import annotations

import re

import pytest

from mc import agent_runtime

# bare `gpt-5` (any provider prefix) and any gemini-2.5-pro variant.
# gpt-5.5 / gpt-5.6-* are different, live ids and must not match.
_RETIRED = re.compile(r'(?:^|/)gpt-5$|gemini-2\.5-pro')


def _runtimes():
    return [
        (name, obj) for name, obj in vars(agent_runtime).items()
        if isinstance(obj, type) and isinstance(getattr(obj, 'MODEL_CHOICES', None), list)
    ]


def test_runtimes_discovered():
    assert len(_runtimes()) >= 5


@pytest.mark.parametrize('name,cls', _runtimes())
def test_no_retired_model_ids(name, cls):
    bad = [mid for mid, _ in cls.MODEL_CHOICES if _RETIRED.search(mid)]
    assert not bad, f'{name}.MODEL_CHOICES offers retired ids: {bad}'
