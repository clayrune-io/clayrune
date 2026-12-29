"""A chat's waiting messages as a POST, for the page.

The Android app re-issues every GET natively and forwards neither `Origin` nor
`Sec-Fetch-Site`, so `refuse_non_human_reader` takes a person on the phone for
an agent and "Send to new chat" never appears. A POST from the app carries
`Origin`, which `refuse_non_human` reads. Same answer as the GET; writes nothing.
"""
from typing import Callable

from flask import Blueprint

from mc.human_only_gate import refuse_non_human


def register(bp: Blueprint, answer: Callable) -> None:
    @bp.post('/api/project/<project>/agent/split-send/<parent>/read')
    def read_split_state(project: str, parent: str):
        refusal = refuse_non_human('view waiting message handoffs')
        if refusal is not None:
            return refusal
        return answer(project, parent)
