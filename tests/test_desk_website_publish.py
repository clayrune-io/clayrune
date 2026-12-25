"""Exercise the human release, actual local Git and owned jobs with a fake deploy."""
import subprocess
import time
from datetime import timedelta

import pytest
import requests

from mc import desk_pieces, desk_tick, desk_website_git, desk_website_release, project_ledger
from mc.blueprints import agent_routes
from test_desk_tick import NOW, edit_store, ledger, stored, version, world  # noqa: F401


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()


@pytest.fixture
def website(world, monkeypatch):
    repo = world.tmp / 'website'
    repo.mkdir()
    git(repo, 'init', '-b', 'website-source')
    git(repo, 'config', 'user.name', 'Desk website test')
    git(repo, 'config', 'user.email', 'desk-test@example.test')
    git(repo, 'config', 'core.autocrlf', 'false')
    (repo / '.gitignore').write_text('_deploy/\n', encoding='utf-8')
    (repo / 'template.html').write_text('<title>{{title}}</title><article>{{body}}</article>', encoding='utf-8')
    (repo / 'blog.html').write_text('<main><!-- desk-posts --></main>', encoding='utf-8')
    (repo / 'journal.txt').write_text('committed notes', encoding='utf-8')
    git(repo, 'add', '--', '.gitignore', 'template.html', 'blog.html', 'journal.txt')
    git(repo, 'commit', '-m', 'Site baseline')
    (repo / 'journal.txt').write_text('dirty editor notes', encoding='utf-8')
    (repo / 'blog-local-draft.html').write_text('private draft', encoding='utf-8')
    deployed = world.tmp / 'deployed'
    monkeypatch.setenv('DESK_TEST_DEPLOY_FOLDER', deployed.as_posix())
    settings = {'repo': str(repo), 'post_template': 'template.html', 'index': 'blog.html',
                'build': 'test -z "$(git branch --show-current)" && mkdir _deploy '
                         '&& cp blog*.html journal.txt _deploy/ && cp -r assets _deploy/',
                'deploy': 'test -z "$(git branch --show-current)" && mkdir -p "$DESK_TEST_DEPLOY_FOLDER" '
                          '&& cp -r _deploy/. "$DESK_TEST_DEPLOY_FOLDER/"'}
    edit_store(lambda data: data['accounts']['ch-blog'].update(
        identity='https://site.example.test/blog', capability='direct',
        account_kind='own_website', website=settings))
    active = set()
    completed = []
    monkeypatch.setattr(project_ledger, '_project_dir', None)
    monkeypatch.setattr(agent_routes, '_register_process', lambda proc, *args: active.add(proc.pid))

    def unregister(pid):
        active.remove(pid)
        completed.append(pid)

    monkeypatch.setattr(agent_routes, '_unregister_process', unregister)
    picture = world.tmp / 'uploads' / 'picture.png'
    picture.write_bytes(b'test attachment')
    piece, vid = version(world, account='ch-blog', cid=None, project_id='alpha', body='Public <text>.')
    desk_pieces.add_asset(piece, path='picture.png')
    return repo, deployed, piece, vid, active, completed


def approve(world, piece, vid, **kwargs):
    digest = desk_pieces.get_piece(piece)['versions'][0]['approvalDigest']
    headers = {} if world.caller['unattended'] else {'Origin': 'http://localhost:5199'}
    return world.client.post(f'/api/desk/pieces/{piece}/versions/{vid}/approve',
                             headers=headers, json={'digest': digest, 'scheduled_at': None, 'passcode': 'proof', **kwargs})


def result(piece, vid):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        with desk_tick._send_lock:
            if not desk_website_release.in_flight(piece, vid):
                return stored(piece, vid)
        time.sleep(0.025)
    pytest.fail('Website job did not complete')


class Response:
    encoding = 'utf-8'

    def __init__(self, text, status=200):
        self.status_code = status
        self.text = text

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def iter_content(self, **_):
        data = self.text.encode()
        yield data[:8]
        yield data[8:]


@pytest.mark.parametrize('with_remote', [False, True])
def test_site_job_checks_live_title_and_retries_a_single_commit(world, website, monkeypatch, with_remote):
    repo, deployed, piece, vid, active, completed = website
    bare = world.tmp / 'remote.git'
    if with_remote:
        subprocess.run(['git', 'init', '--bare', str(bare)], check=True, capture_output=True)
        git(repo, 'remote', 'add', 'origin', str(bare))
        git(repo, 'push', 'origin', 'website-source')
        git(repo, 'add', '--', 'journal.txt')
    original = git(repo, 'rev-parse', 'HEAD')
    original_status = git(repo, 'status', '--short')
    checks = []

    def read(url, **args):
        assert args['allow_redirects'] is False
        assert url.startswith('https://site.example.test/blog-a-post-')
        if with_remote:
            assert git(bare, 'rev-parse', 'website-source') == git(repo, 'rev-parse', 'HEAD')
        page = deployed / url.rsplit('/', 1)[-1]
        assert page.exists()
        checks.append(url)
        return Response('<title>Wrong page</title>' if len(checks) == 1 else page.read_text(encoding='utf-8'))

    monkeypatch.setattr(requests, 'get', read)
    first = approve(world, piece, vid)
    assert first.status_code == 200, first.get_json()
    assert first.get_json()['versions'][0]['state'] == 'sending'
    failed = result(piece, vid)
    assert failed['state'] == 'failed'
    assert 'different page title' in failed['failure']['reason']
    assert ledger() == []
    head = git(repo, 'rev-parse', 'HEAD')
    assert git(repo, 'rev-list', '--count', f'{original}..{head}') == '1'
    assert git(repo, 'log', '-1', '--format=%s') == 'Publish A post'
    assert approve(world, piece, vid).status_code == 200
    published = result(piece, vid)
    assert published['state'] == 'verified_published', published
    assert published['receipt']['permalink'] == checks[0] == checks[1]
    assert [entry['url'] for entry in ledger()] == checks[:1]
    assert git(repo, 'rev-parse', 'HEAD') == head
    assert git(repo, 'branch', '--show-current') == 'website-source'
    assert git(repo, 'status', '--short') == original_status
    assert (repo / 'journal.txt').read_text(encoding='utf-8') == 'dirty editor notes'
    assert (repo / 'blog-local-draft.html').read_text(encoding='utf-8') == 'private draft'
    assert not (deployed / 'blog-local-draft.html').exists()
    assert (deployed / 'journal.txt').read_text(encoding='utf-8') == 'committed notes'
    assert 'Public &lt;text&gt;.' in next(deployed.glob('blog-a-post-*.html')).read_text(encoding='utf-8')
    assert len(list((deployed / 'assets').glob('*.png'))) == 1
    assert (deployed / 'blog.html').read_text(encoding='utf-8').count('<h3>A post</h3>') == 1
    assert not active and len(completed) == (8 if with_remote else 4)
    assert git(repo, 'worktree', 'list').count('\n') == 0


def test_site_release_needs_a_human_approval_and_a_checked_out_branch(world, website, monkeypatch):
    repo, deployed, piece, vid, _, completed = website
    monkeypatch.setattr(requests, 'get', lambda *a, **k: pytest.fail('Unexpected network call'))
    world.caller['unattended'] = True
    assert approve(world, piece, vid).status_code == 403
    assert approve(world, piece, vid, scheduled_at='2028-01-01T00:00:00Z').status_code == 403
    world.caller['unattended'] = False
    git(repo, 'switch', '--detach')
    assert approve(world, piece, vid).status_code == 200
    failure = result(piece, vid)
    assert failure['state'] == 'failed'
    assert 'Check out the website source branch' in failure['failure']['reason']
    assert not completed and not deployed.exists()
    assert git(repo, 'rev-list', '--count', 'website-source') == '1'


@pytest.mark.parametrize('staged', [False, True])
def test_site_release_guides_the_user_through_overlapping_local_changes(world, website, monkeypatch, staged):
    repo, deployed, piece, vid, _, completed = website
    index = repo / 'blog.html'
    index.write_text('dirty editor index', encoding='utf-8')
    if staged:
        git(repo, 'add', '--', 'blog.html')
    git(repo, 'config', 'merge.autostash', 'true')
    original_status = git(repo, 'status', '--short')
    head = git(repo, 'rev-parse', 'HEAD')
    monkeypatch.setattr(requests, 'get', lambda *a, **k: pytest.fail('Unexpected network call'))

    assert approve(world, piece, vid).status_code == 200
    failed = result(piece, vid)
    assert failed['state'] == 'failed'
    assert failed['failure']['code'] == 'website'
    assert 'Continue publishing' in failed['failure']['reason']
    assert 'blog.html' in failed['failure']['reason']
    assert git(repo, 'rev-parse', 'HEAD') == head
    assert git(repo, 'status', '--short') == original_status
    assert not git(repo, 'stash', 'list')
    assert index.read_text(encoding='utf-8') == 'dirty editor index'
    assert not completed and not deployed.exists() and not ledger()
    assert git(repo, 'worktree', 'list').count('\n') == 0

    git(repo, 'restore', '--source=HEAD', '--staged', '--worktree', '--', 'blog.html')
    monkeypatch.setattr(requests, 'get', lambda url, **_: Response(
        (deployed / url.rsplit('/', 1)[-1]).read_text(encoding='utf-8')))
    assert approve(world, piece, vid).status_code == 200
    assert result(piece, vid)['state'] == 'verified_published'
    assert git(repo, 'rev-list', '--count', f'{head}..HEAD') == '1'


@pytest.mark.parametrize('advances', [1, 2])
def test_site_release_rebases_once_if_checked_out_branch_advances(world, website, monkeypatch, advances):
    repo, deployed, piece, vid, _, completed = website
    original = git(repo, 'rev-parse', 'HEAD')
    run_git = desk_website_git.git
    merges = []

    def advance_at_merge(root, *args):
        if root == repo and args[0] == 'merge':
            merges.append(args[-1])
            if len(merges) <= advances:
                filename = f'blog-site-edit-{len(merges)}.html'
                (repo / filename).write_text('Concurrent site edit', encoding='utf-8')
                git(repo, 'add', '--', filename)
                git(repo, 'commit', '-m', 'Concurrent site edit', '--', filename)
        return run_git(root, *args)

    monkeypatch.setattr(desk_website_git, 'git', advance_at_merge)
    monkeypatch.setattr(requests, 'get', lambda url, **_: Response(
        (deployed / url.rsplit('/', 1)[-1]).read_text(encoding='utf-8')))
    assert approve(world, piece, vid).status_code == 200
    final = result(piece, vid)
    assert len(merges) == 2 and merges[0] != merges[1]
    assert git(repo, 'rev-list', '--count', f'{original}..HEAD') == '2'
    assert (repo / 'journal.txt').read_text(encoding='utf-8') == 'dirty editor notes'
    assert git(repo, 'worktree', 'list').count('\n') == 0
    if advances == 1:
        assert final['state'] == 'verified_published', final
        assert final['receipt']['post_id'] == merges[1] == git(repo, 'rev-parse', 'HEAD')
        assert (deployed / 'blog-site-edit-1.html').exists()
    else:
        assert final['state'] == 'failed'
        assert 'source branch advanced' in final['failure']['reason']
        assert not completed and not deployed.exists()
        assert not list(repo.glob('blog-a-post-*.html'))


def served(deployed):
    return lambda url, **_: Response((deployed / url.rsplit('/', 1)[-1]).read_text(encoding='utf-8'))


def test_an_approved_site_post_goes_out_at_its_time(world, website, monkeypatch):
    repo, deployed, piece, vid, _, _ = website
    monkeypatch.setattr(requests, 'get', served(deployed))
    when = NOW + timedelta(hours=2)
    assert approve(world, piece, vid, scheduled_at=when.isoformat()).status_code == 200
    assert stored(piece, vid)['state'] == 'scheduled'
    desk_tick.run_once(when - timedelta(minutes=1))
    assert stored(piece, vid)['state'] == 'scheduled' and not deployed.exists()
    monkeypatch.setattr(desk_tick, '_now', lambda: when + timedelta(seconds=30))
    desk_tick.run_once(when + timedelta(seconds=30))
    published = result(piece, vid)
    assert published['state'] == 'verified_published', published
    assert git(repo, 'log', '-1', '--format=%s') == 'Publish A post'
    desk_tick.run_once(when + timedelta(minutes=2))
    assert len(ledger()) == 1 and git(repo, 'rev-list', '--count', 'HEAD') == '2'


def test_a_timed_site_post_nobody_approved_stays_put(world, website, monkeypatch):
    _, deployed, piece, vid, _, completed = website
    monkeypatch.setattr(requests, 'get', lambda *a, **k: pytest.fail('Unexpected network call'))
    when = NOW + timedelta(hours=2)
    desk_pieces.update_version(piece, vid, {'scheduled_at': when.isoformat()})
    desk_tick.run_once(when + timedelta(minutes=1))
    assert stored(piece, vid)['state'] == 'needs_review'
    assert not completed and not deployed.exists()


def test_a_site_post_changed_after_approval_does_not_go_out(world, website, monkeypatch):
    _, deployed, piece, vid, _, completed = website
    monkeypatch.setattr(requests, 'get', lambda *a, **k: pytest.fail('Unexpected network call'))
    when = NOW + timedelta(hours=2)
    assert approve(world, piece, vid, scheduled_at=when.isoformat()).status_code == 200
    edit_store(lambda data: data['pieces'][piece]['versions'][0].update(body='Not what was approved.'))
    monkeypatch.setattr(desk_tick, '_now', lambda: when)
    desk_tick.run_once(when)
    result(piece, vid)
    assert stored(piece, vid)['state'] in ('needs_review', 'held')
    assert not completed and not deployed.exists()


def test_two_site_posts_due_together_go_out_one_after_the_other(world, website, monkeypatch):
    repo, deployed, piece, vid, _, _ = website
    monkeypatch.setattr(requests, 'get', served(deployed))
    second = version(world, account='ch-blog', cid=None, project_id='alpha', body='Another.', piece='p2', vid='v2')
    when = NOW + timedelta(hours=2)
    for key in ((piece, vid), second):
        assert approve(world, *key, scheduled_at=when.isoformat()).status_code == 200
    monkeypatch.setattr(desk_tick, '_now', lambda: when)
    desk_tick.run_once(when)
    states = {result(piece, vid)['state'], result(*second)['state']}
    assert states == {'verified_published', 'scheduled'}
    desk_tick.run_once(when)
    assert {result(piece, vid)['state'], result(*second)['state']} == {'verified_published'}
    assert git(repo, 'rev-list', '--count', 'HEAD') == '3'


def test_website_title_is_part_of_the_displayed_version(world, website):
    _, _, piece, vid, _, _ = website
    shown = desk_pieces.get_piece(piece)['versions'][0]
    renamed = desk_pieces.update_piece(piece, {'title': 'Changed headline'})['versions'][0]
    assert shown['signInKey'] != renamed['signInKey']
    assert approve(world, piece, vid, digest=shown['approvalDigest']).status_code == 409
    assert stored(piece, vid)['state'] == 'needs_review'
