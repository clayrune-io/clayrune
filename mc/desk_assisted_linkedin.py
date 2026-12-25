"""LinkedIn's fill-in route: the composer opens with the approved text and files in it, and stops.

The engine in `mc/desk_assisted_post.py` runs it; the browser side is
`mc/desk_assisted_linkedin_pane.py`. A person presses LinkedIn's **Post**. Clayrune never does
(Ron, 2026-10-15).

Which accounts: the ones a person already posts by hand (capability `manual`). Nothing about the
account changes. A `direct` account is left as it was.

A Company Page is posted from that page's own admin screen, at an address built from the numeric
`organization_id` on the account record. A personal profile is posted from the feed. Before
anything is typed or attached the composer is read for the name it will post as; another name
stops the run.

NONE of this has been run against the live signed-in LinkedIn. Every one of these is unverified:
  * the two addresses (`FEED_URL`, `PAGE_URL`) and that the admin one stays under
    `/company/<id>/admin`;
  * the signed-in evidence (`SIGNED_IN`);
  * the buttons "Start a post", "Add media" / "Add a photo" and "Next", and the final "Post";
  * the composer dialog, its text box and its file field (`_EDITOR`, `_FILES`);
  * the identity control: a dialog button reading "<name> / Post to ...", else
    `.share-unified-settings-entry-button` (both in the driver);
  * the labels of the control that removes a restored attachment (`_HOLDS_MEDIA`);
  * that line breaks typed into the box stay line breaks;
  * the English interface: every label above is English.
A control that is not found, or found twice, ends the run with `step_failed` and the person
posts by hand. It never clicks something else.

Limits, read 2026-12-24 from LinkedIn Help:
  * 3,000 characters a post: https://www.linkedin.com/help/linkedin/answer/a528176
  * 20 photos, 5 MB each: https://www.linkedin.com/help/linkedin/answer/a527229
  * video: 5 GB and 15 minutes at most, 75 KB and 3 seconds at least:
    https://www.linkedin.com/help/linkedin/answer/a548372
  * file types: https://www.linkedin.com/help/linkedin/answer/a564109 (narrower for video than
    a548372; the narrower list is used)
Those pages do not say whether one post can hold photos and a video, or two videos. Both are
refused here: the composer takes one kind of attachment. Video length is not checked (the Desk
does not record it).
"""
from __future__ import annotations

import os
import re

NETWORK = 'linkedin'
LABEL = 'LinkedIn'
HOME = 'https://www.linkedin.com/feed/'
HOSTS = ('www.linkedin.com',)
CAPABILITIES = ('manual',)           # offered to by-hand accounts; `direct` keeps its own route
MEDIA_KINDS = ('image', 'video')
NEEDS_MEDIA = False                  # a text-only post is fine
MAX_MEDIA = 20
CAPTION_LIMIT = 3000
IMAGE_BYTES = 5 * 1024 * 1024
VIDEO_BYTES = 5 * 1024 ** 3
VIDEO_MIN_BYTES = 75 * 1024
IMAGE_TYPES = ('.jpg', '.jpeg', '.png', '.gif', '.webp')
VIDEO_TYPES = ('.mp4', '.mov', '.webm', '.mkv')

FEED_URL = HOME
PAGE_URL = 'https://www.linkedin.com/company/{organization_id}/admin/page-posts/published/'
PAGE_AREA = '/company/{organization_id}/admin'
_ORG_ID = re.compile(r'[0-9]{1,20}')

_BUTTONS = 'button, [role="button"]'
_DIALOG_BUTTONS = 'div[role="dialog"] button, div[role="dialog"] [role="button"]'
_EDITOR = 'div[role="dialog"] [role="textbox"][contenteditable="true"]'
_FILES = 'div[role="dialog"] input[type="file"]'
_HOLDS_MEDIA = ('Remove media', 'Remove photo', 'Remove video', 'Edit media')

# "Post" is harmless elsewhere (Instagram's menu has one), so it is this route's own final
# button, not a global final word: `route_only` says so, and the engine refuses to click it.
FINAL_SUBMIT = {'css': _DIALOG_BUTTONS, 'label': 'Post', 'route_only': True}

SIGNED_IN = {'css': "a[href*='/notifications/'], a[href*='/mynetwork']", 'timeout_s': 15}
UNCONFIRMED = ' Clayrune could not read which name this will post as: check it before you press Post.'


def _steps(navigate: dict) -> tuple[dict, ...]:
    return (
        navigate,
        {'op': 'click', 'css': _BUTTONS, 'label': 'Start a post',
         'until': {'css': _EDITOR}, 'again_s': 3, 'find_timeout_s': 20},
        # Before anything is attached or typed: who would this post as?
        {'op': 'identity', 'css': _DIALOG_BUTTONS},
        {'op': 'absent', 'css': _DIALOG_BUTTONS, 'labels': _HOLDS_MEDIA,
         'why': 'the composer already holds a picture or video'},
        {'op': 'click', 'css': _DIALOG_BUTTONS, 'label': 'Add media', 'aliases': ('Add a photo',),
         'when': 'media'},
        {'op': 'attach', 'css': _FILES, 'unique': True, 'when': 'media'},
        # A video is processed first: "Next" stays disabled until then. Done when "Post" is back.
        {'op': 'click', 'css': _DIALOG_BUTTONS, 'label': 'Next', 'again_s': 5,
         'until': {'css': _DIALOG_BUTTONS, 'labels': ('Post',)}, 'find_timeout_s': 180, 'when': 'media'},
        {'op': 'identity', 'css': _DIALOG_BUTTONS, 'when': 'media'},
        {'op': 'caption', 'css': _EDITOR, 'replace': True, 'unique': True},
    )


STEPS = _steps({'op': 'navigate', 'url': FEED_URL, 'within': '/feed'})
PAGE_STEPS = _steps({'op': 'navigate', 'url': PAGE_URL, 'within': PAGE_AREA})
VARIANTS = (PAGE_STEPS,)             # checked at import with STEPS


def plan(account: dict, has_media: bool) -> dict:
    """The steps, address and expected names for one account. ValueError when the record does not
    say clearly enough whether this is a Company Page or a personal profile."""
    from mc.desk_accounts import account_kind_of     # lazy: it imports the engine

    kind = account_kind_of(account)
    org = str(account.get('organization_id') or '')
    if org and not _ORG_ID.fullmatch(org):
        raise ValueError("The Company Page number on this account is not a number. Fix it in Connections.")
    if kind == 'organization' and not org:
        raise ValueError('Add the Company Page number (from its admin page address) in Connections.')
    if kind == 'member' and org:
        raise ValueError('This account is saved as a personal profile but also has a Company Page number, '
                         'so Clayrune cannot tell which one to post as.')
    if not kind and not org:
        raise ValueError('This account does not say whether it is a Company Page or a personal profile.')
    steps, home = STEPS, FEED_URL
    if org:
        nav, rest = PAGE_STEPS[0], PAGE_STEPS[1:]
        home = nav['url'].format(organization_id=org)
        steps = ({**nav, 'url': home, 'within': nav['within'].format(organization_id=org)}, *rest)
    if not has_media:
        steps = tuple(s for s in steps if s.get('when') != 'media')
    label = str(account.get('label') or '').removeprefix('in · ')
    names = [n for n in (str(account.get('identity') or '').lstrip('@'), label) if n.strip()]
    return {'steps': steps, 'home': home, 'names': list(dict.fromkeys(names))}


def text_fields(body: str) -> dict[str, str]:
    return {'body': body.replace('\r\n', '\n')}


def validation_errors(body: str, assets: list[dict]) -> list[str]:
    errors = []
    length = len(text_fields(body)['body'])
    if length > CAPTION_LIMIT:
        errors.append(f'LinkedIn takes at most {CAPTION_LIMIT} characters; this is {length}')
    kinds = [a.get('kind') for a in assets]
    videos = kinds.count('video')
    if videos > 1:
        errors.append('LinkedIn takes one video in a post; this post has several')
    if videos and 'image' in kinds:
        errors.append('LinkedIn takes pictures or one video in a post, not both')
    return errors


def file_errors(files: list[tuple[str, str]]) -> list[str]:
    """`files` is (kind, path) for each attachment, already resolved under data/uploads."""
    errors = []
    for kind, path in files:
        name, size = os.path.basename(path), os.path.getsize(path)
        allowed = VIDEO_TYPES if kind == 'video' else IMAGE_TYPES
        if os.path.splitext(name)[1].lower() not in allowed:
            errors.append(f'LinkedIn does not take {name}: use {", ".join(t[1:].upper() for t in allowed)}')
        elif kind == 'video' and size > VIDEO_BYTES:
            errors.append(f'{name} is over LinkedIn\'s 5 GB limit for a video')
        elif kind == 'video' and size < VIDEO_MIN_BYTES:
            errors.append(f'{name} is under LinkedIn\'s 75 KB minimum for a video')
        elif kind == 'image' and size > IMAGE_BYTES:
            errors.append(f'{name} is over LinkedIn\'s 5 MB limit for a picture')
    return errors


def driver_for(profile: str):
    from mc.desk_assisted_linkedin_pane import linkedin_driver_for
    return linkedin_driver_for(profile)
