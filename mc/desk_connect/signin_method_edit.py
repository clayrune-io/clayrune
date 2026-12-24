"""Change "How you sign in" on a saved social account, and nothing else about it.

The method is a note about how the person signs in. Writing it grants nothing,
opens no browser and reads no credential.

`revision` is taken when Edit is opened and covers the sign-in facts only, not
the whole record: one Save on that screen also writes permissions first, and
that must not read as "someone else changed this account".
"""
from __future__ import annotations

import hashlib
import json

from mc import desk
from mc.desk_connect import browser_setup_record, signin_method
from mc.desk_connect.browser_setup import SetupError


def _method(rec: dict) -> str:
    # Same precedence as the Vault rows (`desk_browser_accounts.project`).
    return signin_method.stored(browser_setup_record.of(rec) or rec)


def _revision(rec: dict) -> str:
    setup = browser_setup_record.of(rec) or {}
    facts = [rec.get('platform'), rec.get('identity'), rec.get('browser_profile'), rec.get('signin_method'),
             setup.get('route_id'), setup.get('saved_at'), setup.get('signin_method'), setup.get('refs')]
    return hashlib.sha256(json.dumps(facts, sort_keys=True, default=str).encode('utf-8')).hexdigest()[:24]


def _account(store: dict, account_id: str) -> dict:
    rec = (store.get('accounts') or {}).get(account_id)
    if not isinstance(rec, dict):
        raise SetupError('that account is no longer saved', 404, 'not_found')
    if rec.get('platform') == 'blog':
        raise SetupError('a blog has no sign-in of its own', 400, 'unsupported_account')
    return rec


def _check(rec: dict, revision) -> None:
    if revision != _revision(rec):
        raise SetupError('this account changed since you opened Edit. Close Edit and open it again.',
                         409, 'account_changed')


def view(account_id: str) -> dict:
    with desk._store_lock:
        rec = _account(desk._read_store(), account_id)
        return {'account_id': account_id, 'signin_method': _method(rec), 'revision': _revision(rec)}


def clean(raw) -> str:
    if not isinstance(raw, str) or not raw:
        raise SetupError('choose how you sign in')
    try:
        return signin_method.clean(raw)
    except ValueError as e:
        raise SetupError(str(e)) from e


def update(account_id: str, method: str, revision) -> dict:
    with desk._store_lock:
        store = desk._read_store()
        rec = _account(store, account_id)
        _check(rec, revision)
        unchanged = _method(rec) == method
        if not unchanged:
            setup = browser_setup_record.of(rec)
            if setup is not None:
                setup['signin_method'] = method
            rec['signin_method'] = method
            # A site reference attached to this account shows the same sign-in in
            # Vault. Only one on the same browser profile is the same sign-in.
            profiles = browser_setup_record.held_refs(rec)['profiles']
            for service in (store.get('services') or {}).values():
                held = service.get('browser_connection') if isinstance(service, dict) else None
                if (isinstance(held, dict) and service.get('account_id') == account_id
                        and held.get('browser_profile') in profiles):
                    held['signin_method'] = method
            desk._write_store(store)
        return {'account_id': account_id, 'signin_method': method, 'revision': _revision(rec),
                'unchanged': unchanged}
