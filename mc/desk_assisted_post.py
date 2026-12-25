"""Assisted posting: Clayrune opens a network's own post screen in the signed-in browser pane,
attaches the approved post's media, types its text, and STOPS. A person presses Share/Post.

Standing position (Ron, 2026-10-15): accounts with no usable posting API (Instagram personal
first) get this route instead of an automated publisher. Clayrune NEVER clicks the final submit.
That is enforced here, not left to the route data:

  * a click step whose label is a final-submit word is refused when the route is loaded and
    again at the click, whatever the route says. A route whose own final button is a word that
    is harmless elsewhere (LinkedIn's "Post") marks it `route_only`: refused on that route;
  * the element the page offers must carry exactly the label the step names, so a screen that
    swapped "Next" for "Share" is refused instead of clicked;
  * the run ends by checking the final button is present and reporting it, never touching it.

A route may also say which account capabilities it fills (`CAPABILITIES`, default `assisted`),
that a post needs no file (`NEEDS_MEDIA`), and derive its steps from the account record
(`plan`). Derived steps are checked like written ones, before the browser is touched.

Media: only the files of the one approved piece. Each path comes from the stored piece record
(`assets[].path`, resolved under data/uploads), never from page text or the request. The text
comes from the version's effective body, and a body that changed after approval is refused.

Human-started only (`mc/blueprints/desk_assisted_post_routes.py`). The page is untrusted: no
selector, label, URL or text here is derived from anything the page says.
"""
from __future__ import annotations

import re
import threading
import time
import unicodedata
from typing import Callable, Protocol, cast
from urllib.parse import urlparse

from mc import desk as _desk
from mc import desk_assisted_instagram as _instagram
from mc import desk_assisted_linkedin as _linkedin
from mc import desk_assisted_youtube as _youtube
from mc import desk_pieces as _pieces
from mc.core import _log
from mc.desk_release_stamp import NOT_APPROVED, SAYS_APPROVE_AGAIN, stamp_refusal
from mc.desk_withdrawal import withdraw_stale

# Words that publish. Compared casefolded against a whole label.
FINAL_SUBMIT_LABELS = frozenset({'share', 'publish', 'tweet', 'send', 'submit', 'schedule',
                                 'post now', 'schedule post', 'save'})

# network -> route module. A new network is a new module and a line here.
ROUTES = {_instagram.NETWORK: _instagram, _youtube.NETWORK: _youtube, _linkedin.NETWORK: _linkedin}

# A page is never ready the instant the step before it finished: menus open, dialogs slide in,
# a video is processed. Every click and attach polls for its control up to this long.
FIND_TIMEOUT_S = 10
_POLL_S = 0.25

_run_locks: dict[str, threading.Lock] = {}
_run_locks_guard = threading.Lock()


class AssistedError(Exception):
    def __init__(self, message: str, code: str, status: int = 409, **extra):
        super().__init__(message)
        self.code, self.status, self.extra = code, status, extra


class _StepFailed(Exception):
    pass


class Driver(Protocol):
    """What the engine needs from a browser. `PaneDriver` (mc/desk_assisted_pane.py) is the
    real one; tests hand in a fake."""

    def navigate(self, url: str) -> None: ...
    def wait(self, css: str, timeout_s: float) -> bool: ...
    def locate(self, css: str, labels: list[str]) -> dict | None: ...   # {'x','y','label'} or None
    def click_at(self, x: float, y: float) -> None: ...
    def attach(self, css: str, paths: list[str]) -> bool: ...
    def insert_text(self, css: str, text: str) -> bool: ...
    def replace_text(self, css: str, text: str) -> bool: ...
    def present(self, css: str, label: str) -> bool: ...
    def signed_in_as(self, css: str, label: str) -> str | None: ...    # the handle, or None if unreadable
    def close(self) -> None: ...


class ComposerDriver(Driver, Protocol):
    """What a route with an `identity`, `within` or `unique` step also needs (LinkedIn's)."""

    def identity(self, css: str) -> str | None: ...   # the name the composer will post as
    def path(self) -> str | None: ...                 # the path of the page the pane is on
    def count(self, css: str) -> int: ...


def _norm(label) -> str:
    return ' '.join(str(label or '').split()).casefold()


def is_final_submit(label) -> bool:
    return _norm(label) in FINAL_SUBMIT_LABELS


def capabilities(route) -> tuple:
    """The account capabilities this route fills in for."""
    return getattr(route, 'CAPABILITIES', ('assisted',))


def fills(account: dict) -> bool:
    """Is Post it on this account a fill-in? A by-hand account is filled in only when it names
    its own browser profile: without one there is no sign-in of its own to open."""
    route = ROUTES.get(str(account.get('platform')))
    capability = account.get('capability') or 'manual'
    if route is None or capability not in capabilities(route):
        return False
    return capability == 'assisted' or bool(account.get('browser_profile'))


def _own_final(route) -> str | None:
    """The route's own final button, refused by name whatever the global word list holds."""
    return _norm(route.FINAL_SUBMIT['label']) if route is not None else None


def validate_steps(route, steps) -> None:
    """Raise ValueError if these steps could click a final button or leave the network. Run at
    import on the written steps, and again on any a route derives for one account."""
    ops = {'navigate', 'click', 'wait', 'attach', 'caption', 'identity', 'absent'}
    for i, step in enumerate(steps):
        if step.get('op') not in ops:
            raise ValueError(f'{route.NETWORK}: step {i} has unknown op {step.get("op")!r}')
        if step['op'] == 'click':
            for lab in (step.get('label'), *step.get('aliases', ()), *step.get('dismiss', ())):
                if is_final_submit(lab) or _norm(lab) == _own_final(route):
                    raise ValueError(f"{route.NETWORK}: step {i} clicks {lab!r}, a final-submit button")
        if step['op'] == 'navigate':
            url = urlparse(str(step.get('url') or ''))
            if url.scheme != 'https' or (url.hostname or '').lower() not in route.HOSTS or url.port or url.username:
                raise ValueError(f'{route.NETWORK}: step {i} navigates outside the network')


def validate_route(route) -> None:
    """Raise ValueError if a route could click a final-submit button. Run for every route at
    import, so a bad route module fails the server start, not a person's post."""
    if not route.FINAL_SUBMIT.get('route_only') and not is_final_submit(route.FINAL_SUBMIT['label']):
        raise ValueError(f"{route.NETWORK}: FINAL_SUBMIT label {route.FINAL_SUBMIT['label']!r} "
                         'is not in FINAL_SUBMIT_LABELS')
    if any(not is_final_submit(label) for label in route.FINAL_SUBMIT.get('aliases', ())):
        raise ValueError(f'{route.NETWORK}: unknown final-submit alias')
    for steps in (route.STEPS, *getattr(route, 'VARIANTS', ())):
        validate_steps(route, steps)


for _route in ROUTES.values():
    validate_route(_route)


# -- the approved post --------------------------------------------------------------------

def approved_post(piece_id: str, version_id: str) -> dict:
    """The one post a person approved, as {route, profile, body, media[], account_id}, or
    AssistedError. Everything the run types or attaches is read here, from the store."""
    with _desk._store_lock:
        store = _desk._read_store()
    piece = (store.get('pieces') or {}).get(piece_id)
    if not piece:
        raise AssistedError('piece not found', 'not_found', 404)
    ver = next((v for v in piece.get('versions') or [] if v.get('id') == version_id), None)
    if not ver:
        raise AssistedError('version not found', 'not_found', 404)
    if ver.get('state') not in _pieces.APPROVED_STATES:
        raise AssistedError(f"this version is {ver.get('state')}: only an approved version can be "
                            'opened for posting', 'not_approved')
    unstamped = stamp_refusal(piece, ver, store.get('accounts') or {})
    if unstamped == NOT_APPROVED:
        raise AssistedError(unstamped, 'not_approved')
    if unstamped:
        withdraw_stale(piece_id, version_id)
        again = unstamped if unstamped in SAYS_APPROVE_AGAIN else f'{unstamped}: approve it again'
        raise AssistedError(again, 'changed_after_approval')
    body = _pieces._effective_body(piece, ver)
    acc = (store.get('accounts') or {}).get(ver.get('account_id'))
    if not acc:
        raise AssistedError('the account this version is for is not in the workspace', 'no_account')
    route = ROUTES.get(acc.get('platform'))
    if route is None:
        raise AssistedError(f"there is no assisted route for {acc.get('platform')!r}", 'no_route')
    if not fills(acc):
        raise AssistedError('This account uses the by-hand task. Open the platform and copy the post.', 'no_route')
    if not body:
        raise AssistedError('there is no text to post', 'no_text')
    validator = getattr(route, 'validation_errors', None)
    if validator:
        problems = validator(body, piece.get('assets') or [])
        if problems:
            raise AssistedError('; '.join(problems), 'invalid_post')
    elif len(body) > route.CAPTION_LIMIT:
        raise AssistedError(f'{route.LABEL} takes at most {route.CAPTION_LIMIT} characters; this is {len(body)}',
                            'text_too_long')
    media, kinds = [], []
    for a in piece.get('assets') or []:
        if a.get('kind') not in route.MEDIA_KINDS:
            raise AssistedError(f"{route.LABEL} cannot take a {a.get('kind')} attachment", 'bad_media')
        try:
            media.append(str(_pieces._resolve_under_uploads(a.get('path'))))
            kinds.append(a.get('kind'))
        except _pieces.PieceError as e:
            raise AssistedError(f'attachment {a.get("title") or a.get("id")}: {e}', 'bad_media')
    if not media and getattr(route, 'NEEDS_MEDIA', True):
        raise AssistedError(f'{route.LABEL} needs at least one image or video on the post', 'no_media')
    if len(media) > route.MAX_MEDIA:
        raise AssistedError(f'{route.LABEL} takes at most {route.MAX_MEDIA} files; this post has {len(media)}',
                            'bad_media')
    file_errors = getattr(route, 'file_errors', None)
    problems = file_errors(list(zip(kinds, media))) if file_errors else []
    if problems:
        raise AssistedError('; '.join(problems), 'bad_media')
    post = {'route': route, 'profile': acc.get('browser_profile') or 'main', 'body': body,
            'media': media, 'account_id': acc['id'], 'handle': str(acc.get('identity') or '').lstrip('@')}
    plan = getattr(route, 'plan', None)
    if plan:
        try:
            post.update(plan(acc, bool(media)))       # steps, home, names
            validate_steps(route, post['steps'])
        except ValueError as e:
            raise AssistedError(str(e), 'account_incomplete')
    return post


# -- the run ------------------------------------------------------------------------------

def _reached(driver: Driver, until: dict) -> bool:
    """Has the screen a click was meant to open arrived?"""
    if until.get('labels'):
        return driver.locate(until['css'], list(until['labels'])) is not None
    return driver.wait(until['css'], _POLL_S)


def _attach(driver: Driver, css: str, paths: list[str]) -> bool:
    deadline = time.monotonic() + FIND_TIMEOUT_S
    while not driver.attach(css, paths):
        if time.monotonic() >= deadline:
            return False
        time.sleep(_POLL_S)
    return True


def _click(driver: Driver, step: dict, route=None) -> None:
    label = step['label']
    if is_final_submit(label):
        raise AssistedError(f'refused to click {label!r}: Clayrune never presses the final button',
                            'final_submit_refused', 403)
    labels = [label, *step.get('aliases', ())]
    dismiss = list(step.get('dismiss', ()))
    own_final = _own_final(route)
    for extra in labels + dismiss:
        if is_final_submit(extra) or _norm(extra) == own_final:
            raise AssistedError(f'refused to click {extra!r}: Clayrune never presses the final button',
                                'final_submit_refused', 403)

    def find(wanted: list[str]) -> dict | None:
        hit = driver.locate(step['css'], wanted)
        if hit is None:
            return None
        found = hit.get('label')
        # The page offered something other than what the step names (a screen that changed under
        # us): never click it. A final-submit label is refused loudly, anything else is a plain stop.
        if is_final_submit(found) or _norm(found) == own_final:
            raise AssistedError(f'refused to click {found!r}: Clayrune never presses the final button',
                                'final_submit_refused', 403)
        if _norm(found) not in {_norm(x) for x in wanted}:
            raise _StepFailed(f'the control labelled {found!r} is not {wanted[0]!r}')
        if hit.get('count', 1) > 1:       # two readings of a control: never guess
            raise _StepFailed(f'there is more than one {wanted[0]!r} control')
        return hit

    until = step.get('until')
    deadline = time.monotonic() + step.get('find_timeout_s', FIND_TIMEOUT_S)
    last, clicked_at = None, None
    while True:
        if until and clicked_at is not None and _reached(driver, until):
            return
        notice = find(dismiss) if dismiss else None
        hit = None if notice else find(labels)
        if notice:
            driver.click_at(notice['x'], notice['y'])
            last = None
        elif hit is None:
            last = None
        # Same place twice running: a control still sliding in would be missed by the click.
        elif last is None or abs(hit['x'] - last['x']) > 2 or abs(hit['y'] - last['y']) > 2:
            last = hit
        elif clicked_at is None or time.monotonic() - clicked_at >= step.get('again_s', 4):
            driver.click_at(hit['x'], hit['y'])
            clicked_at, last = time.monotonic(), None
            if not until:
                break
        if time.monotonic() >= deadline:
            raise _StepFailed(f'no visible {label!r} control' if clicked_at is None
                              else f'the page did not move on after {label!r}')
        time.sleep(_POLL_S)
    if step.get('wait_css') and not driver.wait(step['wait_css'], step.get('timeout_s', 8)):
        raise _StepFailed(f'the page did not move on after {label!r}')


_HANDLE = re.compile(r'[A-Za-z0-9._]+')


def _check_signed_in(post: dict, driver: Driver) -> bool:
    """Run on the freshly loaded page, before anything is clicked. Stops if nobody is signed in
    (a sign-in, code, CAPTCHA or account-chooser screen lacks the signed-in evidence) or if the
    page names a different account. True when the page confirmed the post's own account."""
    route = post['route']
    evidence = getattr(route, 'SIGNED_IN', None)
    if evidence and not driver.wait(evidence['css'], evidence.get('timeout_s', 15)):
        raise AssistedError('Sign in here, then try again.', 'sign_in_needed')
    who = getattr(route, 'ACCOUNT', None)
    expected = post.get('handle') or ''
    if not who or not _HANDLE.fullmatch(expected):
        return False
    found = driver.signed_in_as(who['css'], who['label'])
    if not found:
        return False
    if found.casefold() != expected.casefold():
        raise AssistedError(f'The pane is signed in as @{found}, but this post is for @{expected}. Nothing was '
                            f'filled in. Sign in here as @{expected}, then try again.', 'wrong_account')
    return True


def _name(value) -> str:
    return _norm(unicodedata.normalize('NFKC', str(value or '')))


def _check_identity(post: dict, driver: Driver, css: str, attached: bool) -> bool:
    """Who would the open composer post as? Another name stops the run before any text is
    typed. False when the composer does not say."""
    found = cast(ComposerDriver, driver).identity(css)
    if not _name(found):
        return False
    names = post['names']
    if _name(found) not in {_name(n) for n in names}:
        done = 'The files are attached but no text was typed: discard that draft.' if attached \
            else 'Nothing was filled in.'
        network = post['route'].LABEL
        raise AssistedError(f'{network} would post this as "{found}", but this post is for "{names[0]}". {done} '
                            f'If both are the same account, give the account that name in Connections.',
                            'wrong_account')
    return True


def run(post: dict, driver: Driver) -> dict:
    """Walk the route. Returns the ready-for-a-person result, or raises AssistedError('step_failed')
    carrying how far it got. Never clicks the final-submit button."""
    route = post['route']
    steps = post.get('steps') or route.STEPS
    done = 0
    confirmed = attached = False
    for i, step in enumerate(steps):
        op = step['op']
        try:
            if op == 'navigate':
                driver.navigate(step['url'])
                confirmed = _check_signed_in(post, driver)
                area = step.get('within')
                if area and not (str(cast(ComposerDriver, driver).path() or '') + '/').startswith(area.rstrip('/') + '/'):
                    raise _StepFailed('the page opened somewhere else. Check that this sign-in can post there')
            elif op == 'wait':
                if not driver.wait(step['css'], step.get('timeout_s', 8)):
                    raise _StepFailed('the page did not show what was expected')
            elif op == 'click':
                _click(driver, step, route)
            elif op == 'identity':
                confirmed = _check_identity(post, driver, step['css'], attached)
            elif op == 'absent':
                if driver.locate(step['css'], list(step['labels'])) is not None:
                    raise _StepFailed(step['why'])
            elif op == 'attach':
                if step.get('unique') and cast(ComposerDriver, driver).count(step['css']) > 1:
                    raise _StepFailed('there is more than one file field')
                if not _attach(driver, step['css'], post['media']):
                    raise _StepFailed('the file field was not found')
                attached = True
            elif op == 'caption':
                fields = getattr(route, 'text_fields', lambda body: {'body': body})(post['body'])
                write = driver.replace_text if step.get('replace') else driver.insert_text
                if step.get('unique') and cast(ComposerDriver, driver).count(step['css']) > 1:
                    raise _StepFailed('there is more than one text box')
                if not write(step['css'], fields[step.get('field', 'body')]):
                    raise _StepFailed('the text box was not found')
        except _StepFailed as e:
            raise AssistedError(f'stopped at step {i + 1} ({op}): {e}. The pane is left where it is: '
                                'finish this post by hand.', 'step_failed', 502,
                                step=i + 1, op=op, steps_done=done, steps_total=len(steps))
        done += 1
    final = route.FINAL_SUBMIT
    button = '/'.join((final['label'], *final.get('aliases', ())))
    unconfirmed = '' if confirmed else getattr(route, 'UNCONFIRMED', None) or (
        f' Clayrune could not read which account is signed in: check it before you press {button}.')
    return {'ok': True, 'state': 'ready_for_human', 'network': route.NETWORK, 'account_confirmed': confirmed,
            'steps_done': done, 'media': len(post['media']),
            'final_button_present': any(driver.present(final['css'], label)
                                        for label in (final['label'], *final.get('aliases', ()))),
            'message': (f"The post is filled in. Check it in the pane and finish the remaining settings. "
                        f"Press {button} yourself.{unconfirmed}")}


# Stops after which the person's next move is in the pane, and after which they have to sign in.
_PANE_CODES = frozenset({'pane_not_open', 'pane_unavailable', 'sign_in_needed', 'wrong_account', 'step_failed'})
_SIGN_IN_CODES = frozenset({'sign_in_needed', 'wrong_account'})


def prepare(piece_id: str, version_id: str, *, driver_factory: Callable[[str], Driver] | None = None,
            open_pane: Callable[[dict], Callable[[], None]] | None = None) -> dict:
    """Entry point for the route: gate on the approved post, then drive the pane for its
    profile. `open_pane(post)` makes sure that profile's pane is open (mc/desk_assisted_launch.py)
    and returns a function that gives the page back to the viewer's size.
    `driver_factory(profile)` returns a Driver (default: the live pane's)."""
    post = approved_post(piece_id, version_id)
    factory = driver_factory
    if factory is None:
        factory = getattr(post['route'], 'driver_for', None)
        if factory is None:
            from mc.desk_assisted_pane import pane_driver_for
            factory = pane_driver_for
    profile = post['profile']
    with _run_locks_guard:
        lock = _run_locks.setdefault(profile, threading.Lock())
    if not lock.acquire(blocking=False):
        raise AssistedError('a post is already being filled in on this browser profile', 'busy')
    driver, release = None, None
    try:
        if open_pane is not None:
            release = open_pane(post)
        driver = factory(profile)
        _log(f"[desk_assisted_post] start piece={piece_id} version={version_id} "
             f"network={post['route'].NETWORK} media={len(post['media'])}", flush=True)
        out = run(post, driver)
        out.update(piece_id=piece_id, version_id=version_id, profile=profile)
        _log(f"[desk_assisted_post] ready piece={piece_id} version={version_id} "
             f"final_button_present={out['final_button_present']}", flush=True)
        return out
    except AssistedError as e:
        _log(f"[desk_assisted_post] stopped piece={piece_id} version={version_id}: {e.code}", flush=True)
        if e.code in _PANE_CODES:
            e.extra['pane'] = {'profile': profile, 'url': post.get('home') or post['route'].HOME}
        if e.code in _SIGN_IN_CODES and release is not None:
            release()                 # nothing is filled in: a phone may sign in at its own size
        raise
    finally:
        if driver is not None:
            try:
                driver.close()
            except Exception as e:
                _log(f'[desk_assisted_post] closing the driver failed: {type(e).__name__}', flush=True)
        lock.release()
