"""Translate a definitive X refusal into a review action."""
import json


def describe(status: int, detail: str, *, step: str = 'post') -> tuple[str, str]:
    try:
        body = json.loads(detail)
    except ValueError:
        body = None
    if isinstance(body, dict):
        errors = body.get('errors')
        first = errors[0] if isinstance(errors, list) and errors and isinstance(errors[0], dict) else {}
        detail = str(body.get('detail') or first.get('detail') or first.get('message') or body.get('title') or '')
    if status == 401:
        return 'X no longer accepts this sign-in.', 'reconnect'
    if status == 402:
        return 'X requires payment before it will accept this request.', 'x_billing'
    if status == 403 and detail.strip().lower() in ('', 'forbidden', 'unauthorized'):
        return f'X refused this account’s {step} (HTTP 403).', 'reconnect'
    code = 'edit_post' if step == 'post' else 'edit_media'
    if status == 403 and any(word in detail.lower() for word in ('permission', 'permitted', 'scope', 'access token')):
        code = 'reconnect'
    if status == 429:
        return f'X rate-limited this {step}. Try again later.', 'retry'
    return f'X refused the {step} (HTTP {status}): {detail.strip() or "no reason supplied"}', code
