"""The workspace projection of product materials: same answer, far fewer subprocesses."""
import os
import subprocess

import pytest

from mc import desk, desk_presence_projection as proj, desk_product_context as product
from mc import desk_read_guard
from mc.blueprints import desk_routes


@pytest.fixture(autouse=True)
def fresh(tmp_path):
    proj.clear()
    desk_routes.wire(load_projects_fn=lambda: [], load_project_fn=lambda pid: None,
                     store_path=tmp_path / 'desk.json', signals_path=tmp_path / 'signals.jsonl',
                     uploads_root=tmp_path)
    yield
    proj.clear()


@pytest.fixture
def spawned(monkeypatch):
    calls = []
    real = subprocess.run

    def counting(*a, **kw):
        calls.append(a[0] if a else kw.get('args'))
        return real(*a, **kw)
    monkeypatch.setattr(desk_read_guard.subprocess, 'run', counting)
    return calls


def make(tmp_path, name='alpha', git=False):
    root = tmp_path / name
    root.mkdir()
    if git:
        subprocess.run(['git', 'init', '-q', str(root)], check=True, capture_output=True)
    (root / 'README.md').write_text('A real product.', encoding='utf-8')
    return {'id': name, 'name': name, 'project_path': str(root)}, root


def presence(docs=None):
    return {'replies': 'drafts', 'desk_agent': None, 'state': 'active', 'product_docs': docs}


def one(project, pres):
    return proj.presence_projections([(project, pres)])[0]


def set_docs(project, docs):
    desk.upsert_presence(project['id'], {'product_docs': docs}, project=project)


@pytest.mark.parametrize('git', [True, False])
def test_equals_presence_materials(tmp_path, git):
    p, root = make(tmp_path, git=git)
    (root / 'docs').mkdir()
    (root / 'docs' / 'a.md').write_text('a', encoding='utf-8')
    for docs in (None, [], ['README.md', 'docs/a.md', 'missing.md']):
        set_docs(p, docs)
        proj.clear()
        pres = presence(docs)
        assert one(p, pres) == product.presence_materials(p, pres)
        assert one(p, pres) == product.presence_materials(p, pres)   # and from cache
    no_path = {'id': 'z', 'name': 'z'}
    assert one(no_path, presence()) == product.presence_materials(no_path, presence())


def test_fingerprint_tolerates_unvalidated_store_values(tmp_path):
    p, _ = make(tmp_path)
    for docs in (['../x.md', 'C:/x.md', '/abs.md'], 'README.md', [1], ['a.md'] * 9):
        assert proj._fingerprint(p, presence(docs)) is not None


def test_second_call_spawns_no_subprocess(tmp_path, spawned):
    p, _ = make(tmp_path)
    first = one(p, presence())
    assert spawned and first['product_materials'] == ['README.md']
    spawned.clear()
    assert one(p, presence()) == first
    assert spawned == []


def test_batch_runs_every_project_and_keeps_order(tmp_path, spawned):
    rows = [make(tmp_path, f'p{i}')[0] for i in range(5)]
    out = proj.presence_projections([(p, presence()) for p in rows])
    assert [o['product_materials'] for o in out] == [['README.md']] * 5
    spawned.clear()
    assert proj.presence_projections([(p, presence()) for p in rows]) == out
    assert spawned == []


def test_editing_readme_recomputes(tmp_path, spawned):
    p, root = make(tmp_path)
    one(p, presence())
    spawned.clear()
    (root / 'README.md').write_text('A much longer description than before.', encoding='utf-8')
    one(p, presence())
    assert spawned


def test_editing_gitignore_recomputes_and_skips_readme(tmp_path, spawned):
    p, root = make(tmp_path, git=True)
    assert one(p, presence())['product_materials'] == ['README.md']
    spawned.clear()
    (root / '.gitignore').write_text('README.md\n', encoding='utf-8')
    out = one(p, presence())
    assert spawned
    assert out['product_materials'] == []
    assert 'README.md: skipped' in out['product_materials_note']


def test_nested_gitignore_between_file_and_root_recomputes(tmp_path, spawned):
    p, root = make(tmp_path, git=True)
    (root / 'docs').mkdir()
    (root / 'docs' / 'a.md').write_text('a', encoding='utf-8')
    docs = ['docs/a.md']
    set_docs(p, docs)
    assert one(p, presence(docs))['product_materials'] == docs
    spawned.clear()
    (root / 'docs' / '.gitignore').write_text('a.md\n', encoding='utf-8')
    out = one(p, presence(docs))
    assert spawned and out['product_materials'] == []


def test_gitignored_readme_is_still_skipped_from_cache(tmp_path, spawned):
    p, root = make(tmp_path, git=True)
    (root / '.gitignore').write_text('README.md\n', encoding='utf-8')
    first = one(p, presence())
    spawned.clear()
    second = one(p, presence())
    assert spawned == []
    assert first == second and second['product_materials'] == []
    assert 'skipped' in second['product_materials_note']


def test_changing_product_docs_recomputes(tmp_path, spawned):
    p, root = make(tmp_path)
    (root / 'b.md').write_text('b', encoding='utf-8')
    set_docs(p, None)
    assert one(p, presence())['product_materials'] == ['README.md']
    spawned.clear()
    set_docs(p, ['b.md'])
    assert one(p, presence(['b.md']))['product_materials'] == ['b.md']
    assert spawned


def test_max_age_expires_entry(tmp_path, spawned, monkeypatch):
    p, _ = make(tmp_path)
    t = [1000.0]
    monkeypatch.setattr(proj, '_now', lambda: t[0])
    one(p, presence())
    spawned.clear()
    t[0] += proj.MAX_AGE_SECONDS - 1
    one(p, presence())
    assert spawned == []
    t[0] += 2
    one(p, presence())
    assert spawned


def test_cache_holds_paths_and_note_never_text(tmp_path):
    p, _ = make(tmp_path)
    one(p, presence())
    (entry,) = proj._cache.values()
    assert 'A real product.' not in repr(entry)


def test_workspace_route_uses_projection(tmp_path, spawned):
    p, _ = make(tmp_path)
    ws = desk.v1_workspace([p])
    assert ws['projects'][0]['presence']['product_materials'] == ['README.md']
    spawned.clear()
    assert desk.v1_workspace([p]) == ws
    assert spawned == []
