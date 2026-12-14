"""The X sign-in's return page is sent before the release-bound publish runs.

2026-12-14 (Ron's phone): the callback published the approved post and only then
answered, so the built-in browser pane sat on X's spinner for the whole upload.
"""
from mc import desk_oauth as oauth
from mc import desk_reconnect_release


def test_release_bound_publish_runs_after_the_page(monkeypatch):
    ran = []
    monkeypatch.setattr(desk_reconnect_release, 'resume', lambda *a: ran.append(a))
    flow = {'card_signin': {'message': ''}, 'status': 'resuming'}

    desk_reconnect_release.resume_after_signin(flow, 'ch-x', {'piece_id': 'p'})

    assert ran == [('ch-x', {'piece_id': 'p'})] and flow['card_signin']['message'] == ''


def test_handler_writes_the_page_then_runs_the_job(monkeypatch):
    order = []

    def complete(params, later=None):
        later.append(lambda: order.append('publish'))
        return True, 'X is signed in. Your approved post is publishing now.', 'saved'

    monkeypatch.setattr(oauth, '_complete', complete)

    class Page:
        def write(self, body):
            order.append('page')
            assert b'Your approved post is publishing now.' in body

    handler = object.__new__(oauth._CallbackHandler)
    handler.path = oauth.CALLBACK_PATH + '?state=s&code=c'
    handler.wfile = Page()
    for name in ('send_response', 'send_header', 'end_headers'):
        setattr(handler, name, lambda *a: None)

    handler.do_GET()

    assert order == ['page', 'publish']


def test_job_still_runs_when_the_pane_is_already_closed(monkeypatch):
    ran = []

    def complete(params, later=None):
        later.append(lambda: ran.append('publish'))
        return True, 'ok', 'saved'

    monkeypatch.setattr(oauth, '_complete', complete)

    class Gone:
        def write(self, body):
            raise BrokenPipeError()

    handler = object.__new__(oauth._CallbackHandler)
    handler.path = oauth.CALLBACK_PATH + '?state=s&code=c'
    handler.wfile = Gone()
    for name in ('send_response', 'send_header', 'end_headers'):
        setattr(handler, name, lambda *a: None)

    try:
        handler.do_GET()
    except BrokenPipeError:
        pass

    assert ran == ['publish']
