"""mc/state_file_aside.py (MC-1179 pass 03: ML27, S5.1, ML36).

A JSON state file that exists but does not parse is moved aside, byte for
byte, before a fresh one is written. One that merely could not be read is
neither moved nor written over.
"""
import json

import pytest

from mc import state_file_aside as sfa


def _kept(path):
    return sorted(path.parent.glob(path.name + '.corrupt-*'))


def test_no_file_is_an_empty_store_and_nothing_is_logged(tmp_path):
    logs = []
    assert sfa.load(tmp_path / 's.json') is None
    assert sfa.load_for_update(tmp_path / 's.json', log=logs.append) == {}
    assert logs == [] and list(tmp_path.iterdir()) == []


def test_a_good_file_is_returned_and_left_alone(tmp_path):
    p = tmp_path / 's.json'
    p.write_text(json.dumps({'a': 1}), encoding='utf-8')
    assert sfa.load_for_update(p) == {'a': 1}
    assert _kept(p) == [] and p.exists()


def test_an_empty_file_reads_as_empty_and_is_not_moved(tmp_path):
    p = tmp_path / 's.json'
    p.write_text('', encoding='utf-8')
    assert sfa.load_for_update(p) == {}
    assert _kept(p) == []


@pytest.mark.parametrize('raw', [b'{ not json', b'[1, 2]', b'null', b'\x00' * 64,
                                 b'{"a": "\xff\xfe"}'])
def test_a_corrupt_file_is_kept_byte_for_byte_and_logged(tmp_path, raw):
    p = tmp_path / 's.json'
    p.write_bytes(raw)
    logs = []
    assert sfa.load_for_update(p, log=logs.append, what='thing state') == {}
    kept = _kept(p)
    assert len(kept) == 1 and kept[0].read_bytes() == raw
    assert not p.exists()
    assert not kept[0].name.endswith('.json')
    assert any('thing state corrupt' in m and kept[0].name in m for m in logs), logs


def test_a_second_corruption_does_not_replace_the_first_kept_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(sfa.time, 'strftime', lambda *a, **k: '20261224T000000Z')
    p = tmp_path / 's.json'
    p.write_text('first {', encoding='utf-8')
    sfa.load_for_update(p)
    p.write_text('second {', encoding='utf-8')
    sfa.load_for_update(p)
    kept = _kept(p)
    assert sorted(k.read_text(encoding='utf-8') for k in kept) == ['first {', 'second {']


def test_a_file_that_could_not_be_read_is_not_moved_and_raises(tmp_path, monkeypatch):
    p = tmp_path / 's.json'
    p.write_text(json.dumps({'a': 1}), encoding='utf-8')
    real = sfa.Path.read_text

    def locked(self, *a, **k):
        if self == p:
            raise PermissionError(13, 'simulated lock')
        return real(self, *a, **k)

    monkeypatch.setattr(sfa.Path, 'read_text', locked)
    logs = []
    with pytest.raises(sfa.StateFileUnreadable) as ei:
        sfa.load_for_update(p, log=logs.append)
    assert ei.value.corrupt is False
    assert _kept(p) == [] and p.exists()
    assert any('left in place' in m for m in logs), logs


def test_a_corrupt_file_that_cannot_be_moved_is_not_written_over(tmp_path, monkeypatch):
    p = tmp_path / 's.json'
    p.write_text('{ torn', encoding='utf-8')

    def refuse(*a, **k):
        raise PermissionError(13, 'simulated: in use')

    monkeypatch.setattr(sfa.os, 'rename', refuse)
    with pytest.raises(sfa.StateFileUnreadable) as ei:
        sfa.load_for_update(p)
    assert ei.value.corrupt is False            # the caller must not write
    assert p.read_text(encoding='utf-8') == '{ torn'
