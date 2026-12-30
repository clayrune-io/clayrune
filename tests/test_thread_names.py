"""Thread cards use bounded tool-free names and keep their original title as fallback."""
from dataclasses import replace

from mc import thread_names as naming


def test_names_are_cached_capped_and_refreshed_only_after_twenty_messages(tmp_path, monkeypatch):
    monkeypatch.setattr(naming.off_record, 'snapshot', lambda: {})
    monkeypatch.setitem(naming.state.CONFIG, naming.CONFIG_KEY, True)
    calls = []
    service = naming.ThreadNames(
        generate=lambda item: calls.append(item) or '**An extraordinarilylongword times another long label**\n',
        submit=lambda fn, *args: fn(*args),
    )
    now = 1_800_000_000
    cache = tmp_path / 'names.json'
    a = naming.NameInput('a', 'claude', ('a', 'native-a'), 2, now, 'First', 'Latest')
    old = replace(a, sid='old', identifiers=('old',), at=now - naming.RECENT_SECONDS - 1)
    private = replace(a, sid='private', identifiers=('private',))
    registry = {'private': 'marked'}
    assert service.resolve(cache, [a, old, private], registry, now=now) == {}
    result = service.resolve(cache, [a, old, private], registry, now=now)
    assert list(result) == ['a'] and len(result['a']) <= 48
    assert 2 <= len(result['a'].split()) <= 5 and '**' not in result['a'] and '\n' not in result['a']
    service.resolve(cache, [replace(a, count=21)], registry, now=now)
    assert len(calls) == 1
    service.resolve(cache, [replace(a, count=22)], registry, now=now)
    assert [item.count for item in calls] == [2, 22]
    assert 'a' not in service.resolve(cache, [a], {'native-a': 'marked'}, now=now)
    monkeypatch.setitem(naming.state.CONFIG, naming.CONFIG_KEY, False)
    assert service.resolve(cache, [replace(a, count=99)], {}, now=now) == result
    assert len(calls) == 2


def test_daily_limit_survives_worker_recreation_and_failure_keeps_the_name(tmp_path, monkeypatch):
    monkeypatch.setattr(naming.off_record, 'snapshot', lambda: {})
    monkeypatch.setitem(naming.state.CONFIG, naming.CONFIG_KEY, True)
    monkeypatch.setattr(naming, 'DAILY_LIMIT', 2)
    calls = []

    def generate(item):
        calls.append(item.sid)
        if item.count > 2:
            raise RuntimeError('fixture engine unavailable')
        return 'Build review'

    cache = tmp_path / 'names.json'
    service = naming.ThreadNames(generate=generate, submit=lambda fn, *args: fn(*args))
    now = 1_800_000_000
    a = naming.NameInput('a', 'claude', ('a',), 2, now, 'Open', 'Done')
    service.resolve(cache, [a], {}, now=now)
    a = replace(a, count=22)
    assert service.resolve(cache, [a], {}, now=now)['a'] == 'Build review'
    service = naming.ThreadNames(generate=generate, submit=lambda fn, *args: fn(*args))
    b = replace(a, sid='b', identifiers=('b',), count=2)
    assert service.resolve(cache, [a, b], {}, now=now) == {'a': 'Build review'}
    assert calls == ['a', 'a']
    service.resolve(cache, [a, b], {}, now=now + 86400)
    assert calls == ['a', 'a', 'b']


def test_forgotten_between_poll_and_worker_never_reaches_engine(tmp_path, monkeypatch):
    monkeypatch.setitem(naming.state.CONFIG, naming.CONFIG_KEY, True)
    jobs = []
    service = naming.ThreadNames(generate=lambda _: (_ for _ in ()).throw(AssertionError('private input')),
                                 submit=lambda *args: jobs.append(args))
    now = 1_800_000_000
    a = naming.NameInput('a', 'claude', ('a',), 2, now, 'First', 'Latest')
    service.resolve(tmp_path / 'names.json', [a], {}, now=now)
    monkeypatch.setattr(naming.off_record, 'snapshot', lambda: {'a': 'forgotten'})
    run, *args = jobs.pop()
    run(*args)
