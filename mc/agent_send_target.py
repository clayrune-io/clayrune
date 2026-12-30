"""Target-field validation for the HTTP agent send route."""

from collections.abc import Mapping


def target_error(body: Mapping[str, object], session_id: str) -> str | None:
    if 'target_session_id' in body and not session_id:
        return 'Use session_id instead of target_session_id when sending over HTTP.'
    if body.get('require_existing') is True and not session_id:
        return 'The reply requires an existing conversation.'
    return None
