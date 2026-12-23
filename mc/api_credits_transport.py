"""One Messages API call for the API-credits offload (docs/API_CREDITS_BUILD_SPEC.md).

Direct POST over `requests` (already a dependency; no SDK). The Messages API is
the path Anthropic's subscriber-credits page names explicitly, it returns exact
`usage`, and it carries no tools by construction, which is what a toolless
oneshot already promises.

Contract: `send()` never raises. Every outcome is a `TransportResult`; a failure
carries a typed `error_kind` so the caller can decide between "fall back" and
"fall back AND stop offloading". The API key is scrubbed from every error string
before it leaves this module.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional

import requests

from mc import run_ledger

API_URL = 'https://api.anthropic.com/v1/messages'
API_VERSION = '2023-06-01'
# max_tokens is a hard cap on thinking PLUS reply text, and thinking counts even
# when its text is not returned (claude-api skill, shared/model-migration.md:
# "Size max_tokens for the thinking as well as the reply"). Fable 5.x always
# thinks, so the old 8192 cut replies off: the offload was billed, then the
# call reran on the subscription. 16000 is that skill's stated default for a
# NON-streaming request ("keeps responses under SDK HTTP timeouts", SKILL.md
# Common Pitfalls: max_tokens defaults); send() does not stream, so this is the
# ceiling that source endorses here. The models' own output limit is 128K
# (shared/models.md) but that needs streaming. Raise past this only with a
# streaming transport.
DEFAULT_MAX_TOKENS = 16000

# error_kind values
CREDIT_LOW = 'credit_low'        # "Your credit balance is too low ..."
SPEND_LIMIT = 'spend_limit'      # 400 "You have reached your specified API usage limits ..."
AUTH = 'auth'                    # 401 / 403: key rejected
RATE_LIMIT = 'rate_limit'        # 429
SERVER = 'server'                # 5xx / 529 overloaded
TIMEOUT = 'timeout'
NETWORK = 'network'
BAD_REQUEST = 'bad_request'      # other 4xx
BAD_RESPONSE = 'bad_response'    # 200 but unusable body
TRUNCATED = 'truncated'          # stop_reason max_tokens: output is cut short
REFUSED = 'refused'              # stop_reason refusal: a safety classifier declined

# Kinds that mean "this key/org cannot be billed right now": the caller flips the
# budget state to stopped instead of retrying on every call.
HALTING_KINDS = frozenset({CREDIT_LOW, SPEND_LIMIT, AUTH})

_KEY_SHAPE = re.compile(r'sk-ant-[A-Za-z0-9_\-]{6,}')


@dataclass
class TransportResult:
    ok: bool
    text: str = ''
    usage: Dict[str, int] = field(default_factory=dict)
    model: str = ''
    error_kind: str = ''
    error_message: str = ''
    status: int = 0


def scrub(text: Any, api_key: str = '') -> str:
    """Remove the key (exact value and any `sk-ant-...` shape) from a string."""
    s = str(text)
    if api_key:
        s = s.replace(api_key, '[key]')
    return _KEY_SHAPE.sub('[key]', s)


def _usage(raw: Any) -> Dict[str, int]:
    out = {'input_tokens': 0, 'output_tokens': 0,
           'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0}
    if isinstance(raw, dict):
        for k in out:
            v = raw.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
                out[k] = int(v)
    return out


def _classify_http(status: int, message: str) -> str:
    low = message.lower()
    if 'credit balance' in low and 'too low' in low:
        return CREDIT_LOW
    # The org's own monthly spend limit (Console > Limits). Arrives as a 400, so
    # without this it read as BAD_REQUEST and every later call retried it.
    if status != 429 and ('usage limit' in low or 'spend limit' in low
                          or 'spending limit' in low):
        return SPEND_LIMIT
    if status in (401, 403):
        return AUTH
    if status == 429:
        return RATE_LIMIT
    if status >= 500:
        return SERVER
    return BAD_REQUEST


def _ledger_facts(resp: Any) -> Dict[str, Any]:
    """What the run ledger keeps of a reply: outcome and token counts."""
    status = int(getattr(resp, 'status_code', 0) or 0)
    try:
        usage = resp.json().get('usage') if status == 200 else None
    except Exception:
        usage = None
    return {'status': 'ok' if status == 200 else 'failed', 'usage': usage,
            'error_type': '' if status == 200 else f'http_{status}'}


def send(*, api_key: str, model: str, user_text: str, system_text: str = '',
         max_tokens: int = DEFAULT_MAX_TOKENS, timeout: float = 180,
         post: Optional[Callable[..., Any]] = None,
         deadline: Optional[float] = None) -> TransportResult:
    """POST one system + one user message. `post` is injectable for tests."""
    if deadline is not None and post is None:
        from mc.transform_http_deadline import post as deadline_post
        post = lambda *args, **kw: deadline_post(*args, deadline=deadline, **kw)
    post = post or requests.post
    body: Dict[str, Any] = {
        'model': model,
        'max_tokens': max(1, int(max_tokens)),
        'messages': [{'role': 'user', 'content': user_text}],
    }
    if system_text:
        body['system'] = system_text
    headers = {'x-api-key': api_key, 'anthropic-version': API_VERSION,
               'content-type': 'application/json'}
    try:
        with run_ledger.record(provider='anthropic_api', model=model) as run:
            resp = post(API_URL, headers=headers, json=body, timeout=max(1, float(timeout)))
            run.done(**_ledger_facts(resp))
    except (requests.Timeout, TimeoutError):
        return TransportResult(False, error_kind=TIMEOUT,
                               error_message=f'timeout after {timeout}s')
    except Exception as e:
        return TransportResult(False, error_kind=NETWORK,
                               error_message=scrub(f'{type(e).__name__}: {e}', api_key)[:300])
    status = int(getattr(resp, 'status_code', 0) or 0)
    try:
        data = resp.json()
    except Exception:
        data = None
    if status != 200:
        msg = ''
        if isinstance(data, dict):
            err = data.get('error')
            msg = str(err.get('message') if isinstance(err, dict) else err or '')
        if not msg:
            msg = str(getattr(resp, 'text', '') or '')[:300]
        msg = scrub(msg, api_key)[:300]
        return TransportResult(False, error_kind=_classify_http(status, msg),
                               error_message=f'HTTP {status}: {msg}', status=status)
    if not isinstance(data, dict) or not isinstance(data.get('content'), list):
        return TransportResult(False, error_kind=BAD_RESPONSE, status=status,
                               error_message='200 response without a content list')
    text = ''.join(b.get('text', '') for b in data['content']
                   if isinstance(b, dict) and b.get('type') == 'text'
                   and isinstance(b.get('text'), str))
    usage = _usage(data.get('usage'))
    if data.get('stop_reason') == 'max_tokens':
        return TransportResult(False, text=text, usage=usage, status=status,
                               model=str(data.get('model') or model),
                               error_kind=TRUNCATED,
                               error_message=f'output hit max_tokens={body["max_tokens"]}')
    if data.get('stop_reason') == 'refusal':
        # HTTP 200, but the reply is a decline (possibly partial), not an answer.
        # Not ok, like TRUNCATED: usage is kept because the call was billed.
        details = data.get('stop_details')
        category = details.get('category') if isinstance(details, dict) else None
        return TransportResult(False, text=text, usage=usage, status=status,
                               model=str(data.get('model') or model),
                               error_kind=REFUSED,
                               error_message='request refused by safety classifier'
                                             + (f' ({category})' if category else ''))
    return TransportResult(True, text=text, usage=usage, status=status,
                           model=str(data.get('model') or model))
