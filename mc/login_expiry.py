"""Claude sign-in end date: record it, warn before it, mail it once.

Claude Code 2.1.318 added the date a sign-in ends: `loginExpiresAt` in
`claude auth status` JSON and `credential_expires_at` on stream-json `result`
events. Before this, Clayrune only learned a sign-in had lapsed after a run
failed (agent_routes `_scan_for_auth_error`).

Contract
- Unknown is not expired. An absent field (CLI < 2.1.318), a non-string or an
  unparseable string records nothing, never clears a known date, and never
  raises a notice.
- The newest date wins. A recorded date is only replaced by a later one.
- The notice shows from WARN_DAYS before the date until a later date is
  recorded; after the date its wording says the sign-in has ended. It goes
  quiet WARN_DAYS after the date: somebody who moved to an API key or another
  engine never records a later one.
- One email per expiry date. `notified_for` holds the date last mailed and is
  persisted, so repeated runs and server restarts do not re-send; a new date
  re-arms it. Mail honours the ~/.clayrune/mail_paused kill switch: while it
  exists nothing is sent and nothing is marked, so the mail goes out after the
  pause is lifted.
- Never raises into a run: every entry point swallows its own errors.

State lives in one small JSON file OUTSIDE DATA_DIR/projects (CLAUDE.md
"DATA_DIR pollution"); agent_routes.wire() points STATE_PATH at
<data>/claude_login_expiry.json.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from mc import locations
from mc.core import _log

WARN_DAYS = 10
STATE_PATH: Optional[Path] = None  # set by agent_routes.wire(); None = in-memory only
_lock = threading.Lock()
_mem: Dict[str, Any] = {}  # used when STATE_PATH is unset
_threads: list = []  # background senders (tests join these)


def parse_expiry(value: Any) -> Optional[str]:
    """Normalise an ISO-8601 string to 'YYYY-MM-DDTHH:MM:SS.mmmZ' (UTC), or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    s = value.strip()
    if s.endswith(('Z', 'z')):
        s = s[:-1] + '+00:00'
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc)
    return dt.strftime('%Y-%m-%dT%H:%M:%S.') + f'{dt.microsecond // 1000:03d}Z'


def _to_dt(norm: str) -> datetime:
    return datetime.strptime(norm, '%Y-%m-%dT%H:%M:%S.%fZ').replace(tzinfo=timezone.utc)


def parse_auth_status_json(text: Any) -> Optional[str]:
    """`loginExpiresAt` from `claude auth status` stdout, normalised, else None."""
    try:
        data = json.loads(text) if isinstance(text, (str, bytes)) else None
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    return parse_expiry(data.get('loginExpiresAt'))


def parse_result_event(msg: Any) -> Optional[str]:
    """`credential_expires_at` from a stream-json `result` event, else None."""
    if not isinstance(msg, dict):
        return None
    return parse_expiry(msg.get('credential_expires_at'))


def _load() -> Dict[str, Any]:
    if STATE_PATH is None:
        return dict(_mem)
    try:
        data = json.loads(Path(STATE_PATH).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(state: Dict[str, Any]) -> None:
    if STATE_PATH is None:
        _mem.clear()
        _mem.update(state)
        return
    from mc.atomic_json import write_json_atomic
    Path(STATE_PATH).parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(STATE_PATH, state, indent=2)


def record(value: Any) -> Optional[str]:
    """Record a candidate expiry; return the stored (newest) date or None."""
    try:
        norm = parse_expiry(value)
        with _lock:
            state = _load()
            known = parse_expiry(state.get('expires_at'))
            if norm is None:
                return known
            if known is None or _to_dt(norm) > _to_dt(known):
                state['expires_at'] = norm
                _save(state)
                return norm
            return known
    except Exception as e:  # never break a run over bookkeeping
        _log(f'[login-expiry] record failed: {e}', flush=True)
        return None


def notice(now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """The user-facing notice, or None when unknown or outside the window."""
    try:
        with _lock:
            known = parse_expiry(_load().get('expires_at'))
        if known is None:
            return None
        now = now or datetime.now(timezone.utc)
        remaining = _to_dt(known) - now
        window = timedelta(days=WARN_DAYS)
        if remaining > window or remaining <= -window:
            return None
        expired = remaining <= timedelta(0)
        when = _to_dt(known).strftime('%Y-%m-%d %H:%M UTC')
        verb = 'ended' if expired else 'ends'
        return {
            'expires_at': known,
            'expired': expired,
            'days_left': None if expired else remaining.days,
            'text': (f'Your Claude sign-in {verb} on {when}. '
                     'Press Renew in Clayrune to sign in again.'),
        }
    except Exception as e:
        _log(f'[login-expiry] notice failed: {e}', flush=True)
        return None


def _mail_paused() -> bool:
    return (locations.legacy_clayrune_home() / 'mail_paused').exists()


def _deliver(expires_at: str, subject: str, body: str, sender) -> bool:
    """Send; on failure release the claim so a later run retries. Never raises."""
    try:
        if sender is None:
            from mc import question_channel as _qc
            from email.utils import make_msgid
            ok = _qc._send_email(subject, body, None, make_msgid(domain='clayrune.local'))
        else:
            ok = sender(subject, body)
    except Exception as e:
        _log(f'[login-expiry] send failed: {e}', flush=True)
        ok = False
    if not ok:
        with _lock:
            state = _load()
            if state.get('notified_for') == expires_at:
                state.pop('notified_for', None)
                _save(state)
        return False
    _log(f'[login-expiry] mailed notice for {expires_at}', flush=True)
    return True


def notify_once(now: Optional[datetime] = None, *, sender=None, background: bool = False) -> bool:
    """Email the notice once per expiry date.

    True when a mail was sent (or, with background=True, claimed and handed to
    a daemon thread).

    `sender(subject, body)` -> bool is a test seam; the default reuses the
    question channel's mailer (no new SMTP code, no new credentials).
    """
    try:
        n = notice(now)
        if n is None or _mail_paused():
            return False
        with _lock:
            state = _load()
            if state.get('notified_for') == n['expires_at']:
                return False
            # Claim before sending so two runs finishing together send one mail.
            state['notified_for'] = n['expires_at']
            _save(state)
        subject = ('[Clayrune] Claude sign-in has ended' if n['expired']
                   else '[Clayrune] Claude sign-in ends soon')
        body = n['text'] + '\n\n-- Clayrune'
        if background:
            # The claim above is already persisted; the slow send (mailer
            # subprocess, up to 60s) must not hold a stream reader's turn end.
            t = threading.Thread(target=_deliver, args=(n['expires_at'], subject, body, sender),
                                 name='login-expiry-mail', daemon=True)
            t.start()
            _threads.append(t)
            return True
        return _deliver(n['expires_at'], subject, body, sender)
    except Exception as e:
        _log(f'[login-expiry] notify failed: {e}', flush=True)
        return False


def note_result_event(session: Any, msg: Any, *, attended_fn=None, now=None, sender=None) -> None:
    """Hook for a Claude `result` event: record the date, mail if unattended."""
    try:
        if isinstance(session, dict) and (session.get('provider') or 'claude') != 'claude':
            return
        if record(parse_result_event(msg)) is None:
            return
        if attended_fn is None:
            from mc import question_channel as _qc
            if _qc.channel_for(None) == 'off':  # operator turned offline mail off
                return
            attended_fn = lambda s: _qc.is_attended(s, grace=_qc.grace_seconds(None))
        if isinstance(session, dict) and attended_fn(session):
            return
        notify_once(now, sender=sender, background=True)
    except Exception as e:
        _log(f'[login-expiry] result hook failed: {e}', flush=True)
