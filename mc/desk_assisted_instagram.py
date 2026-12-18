"""Instagram's assisted-post route: DATA ONLY (one unit, one file).

Steps the engine in `mc/desk_assisted_post.py` runs in the signed-in pane, in order, ending
with the caption typed and the final button left alone. Adding a network is a new module like
this one plus a line in `ROUTES` there; the engine does not change.

Checked against a live signed-in Instagram on 2026-12-18: Create, its Post entry, the composer
and its file input. NOT yet checked live: the reels notice, Next, the caption box and Share.
A selector that no longer matches ends the run at that step with `step_failed` and the
person finishes by hand; it never clicks something else.

Step keys:
  navigate  url                      open the address
  click     css, label, [aliases], [wait_css]   click the visible element matching `css` whose own text or
                                     icon label equals `label` (case-insensitive). The label
                                     must not be a final-submit word. The engine polls for it.
            [until], [again_s]       click again every `again_s` until this shows: {css, [labels]}
            [dismiss]                labels of a notice to close if one is in the way
            [find_timeout_s]         how long the whole step may take
  wait      css, [timeout_s]         wait for a visible element
  attach    css                      hand the post's media files to the file input matching `css`
  caption   css                      focus the matching element and insert the post's text
"""
from __future__ import annotations

NETWORK = 'instagram'
LABEL = 'Instagram'
HOME = 'https://www.instagram.com/'
HOSTS = ('www.instagram.com', 'instagram.com')
MAX_MEDIA = 10                       # a carousel
MEDIA_KINDS = ('image', 'video')
CAPTION_LIMIT = 2200

# Header actions have been both div[role=button] and <button>; the composer uses both.
_DIALOG_BUTTON = 'div[role="dialog"] div[role="button"], div[role="dialog"] button'
_CAPTION = 'div[role="dialog"] [role="textbox"], div[role="dialog"] textarea'
_MENU = 'a[role="link"], div[role="button"], span'

# The button that publishes. The engine never clicks anything with this label, and finishes by
# confirming it is present, so the person knows the screen is where it should be.
FINAL_SUBMIT = {'css': _DIALOG_BUTTON, 'label': 'Share'}

# Present only for a signed-in person (the same links as profiles/instagram.json signin_check).
SIGNED_IN = {'css': "a[href='/direct/inbox/'], a[href='/explore/']"}
# The navigation's own "Profile" link carries the signed-in handle. NOT yet checked live.
ACCOUNT = {'css': 'a[href]', 'label': 'Profile'}

STEPS: tuple[dict, ...] = (
    {'op': 'navigate', 'url': HOME},
    {'op': 'wait', 'css': 'a[role="link"], div[role="button"]', 'timeout_s': 15},
    # Clicked again if the menu never opens: the link is on screen before the page listens to it.
    {'op': 'click', 'css': _MENU, 'label': 'Create', 'aliases': ('New post',),
     'until': {'css': _MENU, 'labels': ('Post',)}, 'find_timeout_s': 20},
    {'op': 'click', 'css': _MENU, 'label': 'Post', 'wait_css': 'div[role="dialog"]'},
    {'op': 'attach', 'css': 'div[role="dialog"] input[type="file"]'},
    # Crop, then Edit: the same button on both, so press Next until the caption box is there.
    # A video is processed first and can bring up an "are now shared as reels" notice.
    {'op': 'click', 'css': _DIALOG_BUTTON, 'label': 'Next', 'dismiss': ('OK',), 'again_s': 2,
     'until': {'css': _CAPTION}, 'find_timeout_s': 60},
    {'op': 'caption', 'css': _CAPTION},
)
