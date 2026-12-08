"""A conversation's memory state as a POST, for the page.

The Android app re-issues every GET natively and forwards neither `Origin` nor
`Sec-Fetch-Site`, so `refuse_non_human_reader` takes a person on the phone for
an agent and the Forget / Undo dialog cannot open. A POST from the app carries
`Origin`, which `refuse_non_human` reads. Same answer as the GET; writes nothing.
"""
from typing import Callable

from flask import Blueprint

from mc.human_only_gate import refuse_non_human


def register(bp: Blueprint, answer: Callable) -> None:
    @bp.post('/api/project/<project_id>/conversation/<conversation_id>/memory-state/read')
    def read_conversation_memory_state(project_id: str, conversation_id: str):
        refusal = refuse_non_human("read a conversation's memory state")
        if refusal is not None:
            return refusal
        return answer(project_id, conversation_id)
