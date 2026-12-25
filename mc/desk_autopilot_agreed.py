"""Which file contents a person has agreed to send for a campaign (MC-1301 unit 3).

Under an Autopilot grant a picture or video goes out only if a person has already
agreed to that exact content for this campaign. Content is the SHA-256, never
the path, title, asset id or who attached it: caller detection can be forged
(MC-995), a hash cannot be renamed into another one. A person agreed when the
hash is

  * in `approved.autopilot.files` of the current activation (the files of the
    posts included at switch-on, all of them listed on the Confirm sheet), or
  * in the files of a person's approval stamp that still stands on a version of
    the same campaign, sent posts included.

A stamp is written only by the passcode approve routes (`desk_pieces.
approve_version`); no patch route writes `approved`. An Autopilot release writes
`autopilot_files`, never a stamp, so what a grant sent is not thereby agreed to.
Every send-back, edit and campaign move clears the stamp, and it stops counting.

The hashes are the ones the stamp recorded. The old file is read only to confirm
the stamp still covers its post, so nothing on disk can add a hash.
"""
from __future__ import annotations

from mc import desk_release_stamp as _stamp
from mc.core import _log

# A stamp stands on a post that is waiting for its time or has left. A post in
# review, being drafted, skipped or archived is not an approval of anything.
_STANDING_STATES = ('approved', 'scheduled', 'sending', 'submitted', 'verified_published',
                    'you_reported', 'unknown_outcome', 'failed')


def _pairs(value) -> list[tuple]:
    """The well-formed [asset id, sha] pairs of a recorded file list."""
    if not isinstance(value, list):
        return []
    return [(p[0], p[1]) for p in value
            if isinstance(p, (list, tuple)) and len(p) == 2
            and isinstance(p[1], str) and p[1] != _stamp.UNREADABLE]


def _at_switch_on(approved: dict) -> set[str]:
    files = (approved.get('autopilot') or {}).get('files')
    if not isinstance(files, dict):
        return set()
    return {sha for listed in files.values() for _, sha in _pairs(listed)}


def _stamped(store: dict, campaign_id: str, wanted: set[str]) -> set[str]:
    """Those of `wanted` that a standing per-post approval in this campaign covers."""
    found: set[str] = set()
    accounts = store.get('accounts') or {}
    for piece in (store.get('pieces') or {}).values():
        if piece.get('campaign_id') != campaign_id:
            continue
        for version in piece.get('versions') or []:
            stamp = version.get('approved')
            if (not isinstance(stamp, dict) or stamp.get('by') != 'human' or version.get('deleted')
                    or version.get('state') not in _STANDING_STATES):
                continue
            shown = stamp.get('shown')
            if not isinstance(shown, dict) or shown.get('campaign') != campaign_id:
                continue
            covered = {sha for _, sha in _pairs(shown.get('media'))} & (wanted - found)
            if not covered:
                continue
            try:
                stale = _stamp.stamp_refusal(piece, version, accounts, fresh=False)
            except Exception as e:          # fail closed: a stamp that cannot be checked agrees to nothing
                _log(f"[desk_autopilot_agreed] checking the approval of {version.get('id')} failed: {e}",
                     flush=True)
                continue
            if stale is None:
                found |= covered
    return found


def unagreed(store: dict, campaign_id: str, approved: dict, media: list) -> list:
    """The asset ids in `media` ([[asset id, sha]], what would be sent now) whose
    content no person has agreed to for this campaign. Unreadable counts."""
    wanted = {sha for _, sha in media if sha != _stamp.UNREADABLE} - _at_switch_on(approved)
    agreed = _stamped(store, campaign_id, wanted) if wanted and campaign_id else set()
    return [asset_id for asset_id, sha in media
            if sha == _stamp.UNREADABLE or sha in wanted - agreed]
