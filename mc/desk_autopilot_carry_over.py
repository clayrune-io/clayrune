"""Start-up carry-over of a Desk store that predates Autopilot (unit 15A).

Before Autopilot a started campaign's own approval let the Desk send for it. Since
`mc/desk_autopilot.py` only a person's Activate, Confirm and passcode write a grant
(`approved.autopilot.enabled`), so an old approval is no longer a grant. This module
takes that on once per store and says so in the store:

* it writes a dated copy of the store file beside it BEFORE any change;
* it adds ONE top-level record, `autopilot_carry_over`, saying which campaigns were
  carried over and what each looked like (state, whether it held an old approval).
  Nothing else in the store is touched: no campaign, post, version, ledger row, state,
  text, date, account, approval or colour changes, and a paused campaign stays paused;
* Autopilot is off on every carried-over campaign. Off is the absence of a grant, so
  nothing is written to switch it off, and `autopilot_off` stays unset ("never
  activated", `off: null` in `docs/DESK_AUTOPILOT_CONTRACT.md`). A grant is never
  written here: that stays with the human-only Activate route.

Idempotent. A store carrying the record, a grant, or an `autopilot_off` record already
has the new shape and is left byte for byte as it is, with no copy and no log line.
The campaign trash is not read: a campaign restored from it comes back with Autopilot
off already.

Runs from `server.boot()` only. A test points it at a temporary file; it never runs on
import and never reaches `data/` by itself.
"""
from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path

from mc.core import _atomic_write_text, _log, now_iso

KEY = 'autopilot_carry_over'
COPY_INFIX = '.pre-autopilot-'


def plan(store: object) -> dict:
    """What a run would do to this parsed store. Pure and read-only.

    `needed` is true when the store has campaigns and no sign of the new shape.
    `campaigns` maps each campaign id to its state and old-approval record."""
    out: dict = {'needed': False, 'reason': '', 'campaigns': {}}
    if not isinstance(store, dict):
        out['reason'] = 'not an object'
        return out
    campaigns = store.get('campaigns')
    if KEY in store:
        out['reason'] = 'already carried over'
        return out
    if not isinstance(campaigns, dict) or not campaigns:
        out['reason'] = 'no campaigns'
        return out
    from mc import desk_autopilot
    for cid, camp in campaigns.items():
        if not isinstance(camp, dict):
            continue
        if desk_autopilot.grant(camp) or 'autopilot_off' in camp:
            out['reason'] = 'already has the Autopilot shape'
            out['campaigns'] = {}
            return out
        approved = camp.get('approved')
        out['campaigns'][cid] = {
            'state': camp.get('state'),
            'had_approval': isinstance(approved, dict),
            'approved_at': approved.get('at') if isinstance(approved, dict) else None,
        }
    out['needed'] = bool(out['campaigns'])
    out['reason'] = 'predates Autopilot' if out['needed'] else 'no campaigns'
    return out


def _dated_copy(path: Path, raw: bytes) -> Path:
    """Write `raw` beside the store. Never overwrites an earlier copy."""
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    target = path.with_name(f'{path.name}{COPY_INFIX}{stamp}')
    n = 1
    while target.exists():
        n += 1
        target = path.with_name(f'{path.name}{COPY_INFIX}{stamp}-{n}')
    with open(target, 'xb') as fh:
        fh.write(raw)
    if target.read_bytes() != raw:
        target.unlink()
        raise OSError(f'{target.name} did not read back as written')
    return target


def run(path: Path | None = None, *, dry_run: bool = False) -> dict:
    """Carry the store at `path` (default: the wired Desk store) over, once.

    Returns the plan plus `changed` and `copy` (the copy's file name). Never raises:
    a store that cannot be read, copied or written is left as it is and the reason is
    logged. `dry_run` reads and plans only."""
    from mc import desk, desk_autopilot
    path = path if path is not None else desk.STORE_PATH
    result: dict = {'needed': False, 'changed': False, 'copy': None, 'campaigns': {}, 'reason': ''}
    if path is None:
        result['reason'] = 'no store path'
        return result
    try:
        with desk_autopilot.send_lock, desk._store_lock:
            desk._guard.check_writable(path)
            if not path.is_file():
                result['reason'] = 'no store file'
                return result
            raw = path.read_bytes()
            store = json.loads(raw.decode('utf-8'))
            result.update(plan(store))
            if not result['needed'] or dry_run:
                return result
            copy_path = _dated_copy(path, raw)
            result['copy'] = copy_path.name
            carried = copy.deepcopy(store)
            carried[KEY] = {'at': now_iso(), 'copy': copy_path.name,
                            'campaigns': copy.deepcopy(result['campaigns'])}
            _atomic_write_text(path, json.dumps(carried, indent=2, ensure_ascii=False))
            result['changed'] = True
            _log(f"[desk] Autopilot carry-over: {len(result['campaigns'])} campaign(s) carried over "
                 f"with Autopilot off; store copied to {copy_path.name}", flush=True)
    except Exception as e:
        result['changed'] = False
        _log(f'[desk] Autopilot carry-over failed, store left as it was: {e}', flush=True)
    return result
