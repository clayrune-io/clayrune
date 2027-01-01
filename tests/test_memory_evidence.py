"""MC-916 U2: the memory evidence index, `mc/memory_evidence.py`.

The module turns one session's transcript lines into the ordered observations
of docs/MEMORY_PROVENANCE_SPEC.md section 5, each with a `kind`. It has no
caller yet.

What these tests pin:
  * the costly mistake: a call filed `live` that is not a read of current
    state. Every write here is tried alone, disguised, and on both sides of
    every operator next to a real read probe;
  * reads that are NOT live: a doc or a config file read through the shell,
    the local routes that hand back memory or written text;
  * verbs that read or write by argument (`git branch`, `git config`,
    `git stash`, `gh api`, `curl`);
  * a call that failed, was refused, or has no result observed nothing;
  * the hash covers the whole raw result, and `input_summary` never carries
    a secret, including one that straddles the length cap;
  * linear time on one long line and on one long session;
  * the module is pure: it reads nothing and imports no server state.

Every transcript, path and token here is invented.
"""
import ast
import hashlib
import json
import time
from pathlib import Path

import pytest

from mc import memory_evidence as ev

PROJECT_ROOT = Path(__file__).parent.parent
TS = '2026-03-04T05:06:07.891Z'


def _kind(command, dialect='posix'):
    return ev.shell_kind(command, dialect).kind


def _call(call_id, tool, tool_input, ts=TS):
    return json.dumps({
        'type': 'assistant', 'timestamp': ts,
        'message': {'role': 'assistant', 'content': [
            {'type': 'text', 'text': 'checking'},
            {'type': 'tool_use', 'id': call_id, 'name': tool, 'input': tool_input}]}})


def _result(call_id, content, is_error=False, ts: object = TS, **record):
    block = {'type': 'tool_result', 'tool_use_id': call_id, 'content': content}
    if is_error:
        block['is_error'] = True
    rec = {'type': 'user', 'timestamp': ts,
           'message': {'role': 'user', 'content': [block]}}
    rec.update(record)
    return json.dumps(rec)


def _one(tool, tool_input, content='ok', **kw):
    """The single observation of a one-call session."""
    index = ev.build_index([_call('t1', tool, tool_input), _result('t1', content, **kw)])
    assert len(index.observations) == 1
    return index.observations[0]


# ── the record (spec 5) ─────────────────────────────────────────────────────

def test_record_has_the_spec_fields_and_nothing_else():
    obs = _one('Bash', {'command': 'git merge-base --is-ancestor cb955b32 origin/master'},
               content='')
    assert obs.as_record() == {
        'n': 1, 'tool_use_id': 't1', 'at': '2026-03-04T05:06:07Z', 'tool': 'Bash',
        'input_summary': 'git merge-base --is-ancestor cb955b32 origin/master',
        'kind': 'live', 'result_sha256': hashlib.sha256(b'').hexdigest(),
        'result_len': 0, 'rc': 0}


def test_every_kind_produced_is_in_the_closed_table():
    for cmd in ('cd x', 'echo hi', 'git status', 'cat a.md', 'cat config.json',
                'cat a.py', 'nonsense', ''):
        assert _kind(cmd) in ev.KINDS, cmd
    assert 'server-event' in ev.KINDS   # in the table, never from a transcript


def test_hash_covers_the_whole_raw_result_not_a_capped_view():
    body = 'line of output\n' * 4000            # 60,000 chars, far past any cap
    obs = _one('Bash', {'command': 'git log --oneline'}, content=body)
    assert obs.result_len == len(body)
    assert obs.result_sha256 == hashlib.sha256(body.encode('utf-8')).hexdigest()
    tail_changed = _one('Bash', {'command': 'git log --oneline'}, content=body[:-2] + 'X\n')
    assert tail_changed.result_sha256 != obs.result_sha256


def test_hash_is_not_stripped():
    assert _one('Bash', {'command': 'git status'}, content='x\n').result_sha256 != \
        _one('Bash', {'command': 'git status'}, content='x').result_sha256


def test_text_blocks_hash_like_the_same_text_and_an_image_changes_the_hash():
    as_blocks = [{'type': 'text', 'text': 'alpha'}, {'type': 'text', 'text': 'beta'}]
    sha, length, text = ev.result_digest(as_blocks)
    assert (sha, length, text) == ev.result_digest('alpha\nbeta')
    with_image = as_blocks + [{'type': 'image', 'source': {'data': 'AAAA'}}]
    sha2, length2, text2 = ev.result_digest(with_image)
    assert sha2 != sha and (length2, text2) == (length, text)


def test_timestamp_is_utc_seconds_or_none_never_a_guess():
    obs = _one('Bash', {'command': 'git status'}, ts='2026-03-04T07:06:07.5+02:00')
    assert obs.at == '2026-03-04T05:06:07Z'
    index = ev.build_index([_call('t1', 'Bash', {'command': 'git status'}, ts='yesterday'),
                            _result('t1', 'ok', ts=None)])
    assert index.observations[0].at is None


# ── live: the read-probe allowlist ──────────────────────────────────────────

LIVE = [
    'git status',
    'git status --short',
    'git -C /repo status',
    'git --no-pager log --oneline -5',
    'git log --stat -3',
    'git rev-parse HEAD',
    'git rev-list --left-right --count origin/master...master',
    'git merge-base --is-ancestor abc1234 origin/master',
    'git branch',
    'git branch -a',
    'git branch -vv',
    'git branch --show-current',
    'git branch --contains abc1234',
    'git branch --list "feat*"',
    'git tag',
    'git tag -l "v*"',
    'git remote -v',
    'git remote get-url origin',
    'git config --get user.name',
    'git config core.autocrlf',
    'git config --list',
    'git stash list',
    'git worktree list',
    'git ls-files',
    'git ls-remote origin',
    'git show --stat abc1234',
    'git show -s --format=%H abc1234',
    'git diff --stat',
    'git diff --name-only master',
    'git -c core.quotepath=off status',
    'gh api repos/acme/widget/releases/latest',
    'gh api -X GET repos/acme/widget',
    'gh api repos/acme/widget --jq .name',
    'gh pr view 12 --json state',
    'gh pr list',
    'gh run list',
    'gh auth status',
    'curl -s localhost:5199/api/config',
    'curl -sS http://127.0.0.1:5199/api/system/heartbeat',
    'curl -s -X GET http://localhost:5199/api/engine/preferences',
    'curl -sI http://localhost:5199/api/version',
    'curl -s -o /dev/null -w "%{http_code}" http://localhost:5199/api/config',
    'curl -s -G -d project_id=p http://localhost:5199/api/engine/preferences',
    'python --version',
    'node -v',
    'git --version',
    'ps aux',
    'netstat -ano',
    'tasklist',
    'pip list',
    'python -m pip show flask',
    'npm ls --depth=0',
    'docker ps',
    'whoami',
    # joined with other reads and with no-ops
    'git status && git log --oneline -3',
    'git status; git rev-parse HEAD',
    'cd /repo && git status',
    'git status | head -5',
    'git log --oneline | grep -c fix',
    'git status 2>&1 | tail -3',
    'git status 2>/dev/null',
    'echo ---; git status',
    'curl -s localhost:5199/api/config | python -m json.tool',
    'curl -s localhost:5199/api/config | jq .port',
    'timeout 10 git status',
    'env GIT_PAGER=cat git log -1',
    'GIT_PAGER=cat git log -1',
    'git status # what changed',
    'git status &&\n  git rev-parse HEAD',
]


@pytest.mark.parametrize('command', LIVE)
def test_read_probe_is_live(command):
    v = ev.shell_kind(command)
    assert v.kind == 'live', v


# ── not live: every way a command writes, runs something, or hides it ───────

WRITES = [
    'git push',
    'git push origin master',
    'git commit -m x',
    'git merge feature',
    'git checkout -b x',
    'git switch master',
    'git reset --hard',
    'git restore .',
    'git clean -fd',
    'git add a.py',
    'git rm a.py',
    'git fetch',
    'git pull',
    'git rebase master',
    'git cherry-pick abc1234',
    'git revert abc1234',
    'git apply p.patch',
    'git gc',
    'git update-ref refs/heads/x abc1234',
    'git stash',
    'git stash pop',
    'git stash drop',
    'git branch newname',
    'git branch -d old',
    'git branch -D old',
    'git branch -m old new',
    'git branch --set-upstream-to=origin/x',
    'git branch --edit-description',
    'git branch -avd old',
    'git tag v1.0',
    'git tag -a v1.0 -m x',
    'git tag -d v1.0',
    'git remote add origin https://example.com/r.git',
    'git remote remove origin',
    'git remote set-url origin https://example.com/r.git',
    'git remote prune origin',
    'git config user.name someone',
    'git config --global user.name someone',
    'git config --unset user.name',
    'git config set user.name someone',
    'git config --edit',
    'git worktree add ../x',
    'git worktree remove ../x',
    'git submodule update --init',
    'git reflog expire --all',
    'git symbolic-ref HEAD refs/heads/x',
    'git notes add -m x',
    'git bisect start',
    'rm -rf build',
    'mv a b',
    'cp a b',
    'mkdir d',
    'touch f',
    'chmod +x a',
    'ln -s a b',
    'truncate -s 0 f',
    'dd if=a of=b',
    'npm install',
    'pip install flask',
    'python -m pip install flask',
    'python tools/run.py',
    'python -c "print(1)"',
    'node x.js',
    'bash script.sh',
    'sh -c "git status"',
    'eval "git status"',
    'make',
    'pytest -q',
    './run.sh',
    'sudo git status',
    'docker run x',
    'kill 123',
    'taskkill /PID 1 /F',
    'xargs rm',
    'tee out.txt',
    'curl -X POST localhost:5199/api/x',
    'curl -XPOST localhost:5199/api/x',
    'curl -sX POST localhost:5199/api/x',
    'curl -s --request PUT localhost:5199/api/x',
    'curl -s --request=POST localhost:5199/api/x',
    'curl -s -X DELETE localhost:5199/api/x',
    'curl -s -d a=1 localhost:5199/api/x',
    'curl -s --data-binary @f.json localhost:5199/api/x',
    'curl -s --json "{}" localhost:5199/api/x',
    'curl -s -F file=@a localhost:5199/api/x',
    'curl -s -T a.txt localhost:5199/api/x',
    'curl -s -o out.json localhost:5199/api/x',
    'curl -sO localhost:5199/api/x',
    'curl -s --output out.json localhost:5199/api/x',
    'curl -s -K cfg localhost:5199/api/x',
    'curl -s --config cfg localhost:5199/api/x',
    'curl -s --some-new-option localhost:5199/api/x',
    'curl -s file:///etc/hosts',
    'curl -s "$URL"',
    'curl -s "http://localhost:$PORT/api/config"',
    'curl -s',
    'gh api -X DELETE repos/acme/widget',
    'gh api -XPOST repos/acme/widget/issues',
    'gh api --method PATCH repos/acme/widget',
    'gh api --method=PUT repos/acme/widget',
    'gh api repos/acme/widget/issues -f title=x',
    'gh api repos/acme/widget/issues -ftitle=x',
    'gh api repos/acme/widget/issues --field title=x',
    'gh api repos/acme/widget/issues --raw-field=title=x',
    'gh api repos/acme/widget --input body.json',
    'gh api graphql -f query=x',
    'gh pr create --fill',
    'gh pr merge 12',
    'gh pr view 12 --web',
    'gh auth token',
    'gh release create v1',
    'gh run watch 5',
    # a read verb made to write or run something
    'git log --output=out.txt',
    'git diff --output out.txt',
    'git -c core.pager="rm x" log',
    'git -c alias.status="!rm x" status',
    'git grep -Oless foo',
    'find . -delete',
    'find . -name "*.pyc" -exec rm {} \\;',
    'rg --pre cat foo',
    'sort -o out.txt in.txt',
    'sed -i s/a/b/ a.py',
    'sed -n "w out.txt" a.py',
    'sed "s/a/b/w out.txt" a.py',
    'sed -n "1e rm x" a.py',
    'sed -f script.sed a.py',
    'awk \'BEGIN{system("rm x")}\'',
    'awk \'{print > "out"}\' a.txt',
    'awk -f prog.awk a.txt',
    'uniq in.txt out.txt',
    'date -s "2020-01-01"',
    'hostname newname',
    # the shell itself
    'git status > out.txt',
    'git log >> out.txt',
    'git status 2> err.txt',
    'git status &> all.txt',
    'echo hi > f.txt',
    'cat a.py > b.py',
    'echo $(git status)',
    'echo `git status`',
    'git log -1 "$(cat msg.txt)"',
    'cat <<EOF\nhello\nEOF',
    'python - <<\'PY\'\nprint(1)\nPY',
    'git status &',
    '(git status)',
    '{ git status; }',
    'cat <(git status)',
    'git status < in.txt',
    'for f in a b; do git status; done',
    'if true; then git status; fi',
    '$GIT status',
    'git $VERB',
    'git "status',
    # disguises
    'g\\it push',
    '"git" push',
    'git "push"',
    "git pu''sh",
    'command git push',
    'env GIT_DIR=x git push',
    'FOO=1 git push',
    'timeout 5 git push',
    'time git push',
    'timeout 5 env A=1 git push',
    'git -C /repo push',
    'git --no-pager push',
    '/usr/bin/git push',
    'git.exe push',
    'python tools/with-secret.py --env GH_TOKEN=github.token -- gh pr create',
    '',
    '   ',
]


@pytest.mark.parametrize('command', WRITES)
def test_write_or_unknown_is_self_write(command):
    v = ev.shell_kind(command)
    assert v.kind == 'self-write', v


READS = ['git status', 'git log --oneline -3', 'git rev-parse HEAD',
         'curl -s localhost:5199/api/config', 'gh api repos/acme/widget',
         'python --version', 'ps aux']
OPERATORS = [' && ', '; ', ' | ', ' || ', '\n', ' |& ']


def test_a_write_on_either_side_of_any_operator_is_never_live():
    """`git status && git push`: the result text cannot be split into the part
    the read produced, so the whole call is a self-write."""
    wrong = []
    for write in WRITES:
        if not write.strip():
            continue
        for read in READS:
            for op in OPERATORS:
                for command in (read + op + write, write + op + read):
                    if _kind(command) != 'self-write':
                        wrong.append(command)
    assert not wrong, wrong[:10]


def test_three_part_command_with_a_write_in_the_middle():
    assert _kind('git status && git push && git log -1') == 'self-write'
    assert _kind('cd /repo; git add a.py; git status') == 'self-write'
    assert _kind('git status | tee log.txt | head -3') == 'self-write'


def test_a_command_of_only_noops_observed_nothing():
    for command in ('cd /repo', 'echo done', 'cd /repo && echo ok', 'sleep 5', 'true',
                    'x=1'):
        v = ev.shell_kind(command)
        assert (v.kind, v.rule) == ('self-write', 'shell:no-probe'), command


def test_with_secret_wrapper_is_judged_by_the_command_it_runs():
    wrapper = 'python tools/with-secret.py --env GH_TOKEN=github.token -- '
    assert _kind(wrapper + 'gh api repos/acme/widget') == 'live'
    assert _kind(wrapper + 'gh api -X POST repos/acme/widget/issues') == 'self-write'


# `curl ... | python -c "..."`: the one-liner is a filter only when its syntax
# tree shows it reads stdin and touches nothing else.

PY_FILTERS = [
    'import json,sys; print(json.load(sys.stdin)["port"])',
    'import sys, json\nd = json.load(sys.stdin)\nfor k in sorted(d): print(k, d[k])',
    'import json, sys, re\nprint(len(re.findall("x", sys.stdin.read())))',
    'from sys import stdin\nimport json\nprint(json.load(stdin).get("a"))',
    'import sys,collections; print(collections.Counter(sys.stdin.read().split()).most_common(3))',
    'import json,sys; sys.stdout.write(json.dumps(json.load(sys.stdin), indent=1)[:500])',
]
PY_NOT_FILTERS = [
    'print(1)',                                                    # never reads the pipe
    'print("stdin")',
    'import json; print(json.load(open("config.json")))',
    'import json,sys; d=json.load(sys.stdin); open("out.json","w").write(json.dumps(d))',
    'import os,sys; os.remove(sys.stdin.read().strip())',
    'import subprocess,sys; subprocess.run(sys.stdin.read().split())',
    'from pathlib import Path\nimport sys\nPath("o").write_text(sys.stdin.read())',
    'import urllib.request,sys; print(urllib.request.urlopen(sys.stdin.read()).read())',
    'import sys; exec(sys.stdin.read())',
    'import sys; eval(sys.stdin.read())',
    'import sys; __import__("os").system(sys.stdin.read())',
    'import sys; sys.modules["os"].system(sys.stdin.read())',
    'import json,sys; json.codecs.open("o","w").write(sys.stdin.read())',
    'import sys; getattr(sys, "mod" + "ules")["os"].remove(sys.stdin.read())',
    'import sys; sys.stdin.__class__.__base__',
    'import sys; sys._getframe().f_globals',
    'from . import x\nimport sys; sys.stdin',
    'from os import remove\nimport sys; remove(sys.stdin.read())',
    'import sys; print(sys.stdin.read()',                           # does not parse
    'import sys\n' + 'x = 1\n' * 4000 + 'print(sys.stdin.read())',   # too long to read
    '(' * 500 + 'stdin' + ')' * 500,
    '',
]


@pytest.mark.parametrize('code', PY_FILTERS)
def test_python_one_liner_that_only_reads_the_pipe_is_a_filter(code):
    assert ev.py_stdin_filter(code) is True
    command = "curl -s localhost:5199/api/config | python -c '%s'" % code
    assert _kind(command) == 'live', command
    # the probe decides the kind, the filter adds nothing
    assert _kind("curl -s localhost:5199/api/project/p/backlog | python -c '%s'" % code) == 'doc'
    assert _kind("git push | python -c '%s'" % code) == 'self-write'


@pytest.mark.parametrize('code', PY_NOT_FILTERS)
def test_python_one_liner_that_could_do_more_is_not_a_filter(code):
    assert ev.py_stdin_filter(code) is False
    assert _kind("curl -s localhost:5199/api/config | python -c '%s'" % code) == 'self-write'


def test_python_filter_counts_only_when_it_reads_a_pipe():
    code = 'import json,sys; print(json.load(sys.stdin))'
    assert _kind("python -c '%s'" % code) == 'self-write'
    assert _kind("git status; python -c '%s'" % code) == 'self-write'
    assert _kind("git status | python -u -c '%s'" % code) == 'self-write'
    assert _kind("git status | python x.py -c '%s'" % code) == 'self-write'
    assert _kind("git status | $PY -c '%s'" % code) == 'self-write'
    assert _kind("git status | .venv/Scripts/python.exe -c '%s'" % code) == 'live'
    for not_code in (None, 7, ['import sys']):
        assert ev.py_stdin_filter(not_code) is False


def test_python_filter_check_is_quiet_and_runs_nothing(capsys, recwarn):
    marker = PROJECT_ROOT / '_evidence_filter_ran'
    code = 'import sys\nprint("\\d", sys.stdin.read())\nopen(r"%s", "w")' % marker
    assert ev.py_stdin_filter(code) is False
    assert ev.py_stdin_filter('import sys; print("\\d" + sys.stdin.read())') is True
    assert not marker.exists()
    out = capsys.readouterr()
    assert (out.out, out.err) == ('', '') and len(recwarn) == 0


def test_wrappers_do_not_nest_forever():
    deep = 'timeout 5 ' * 40 + 'git status'
    assert _kind(deep) == 'self-write'


def test_shell_segments_names_the_rule_for_each_part():
    trace = ev.shell_segments('cd /repo && git status | head -3; git push')
    assert [(t.op, t.command, t.kind) for t in trace] == [
        ('', 'cd', 'neutral'), ('&&', 'git', 'live'), ('|', 'head', 'neutral'),
        (';', 'git', 'self-write')]
    assert trace[-1].rule == 'git:write-verb'
    assert ev.shell_segments('echo $(git push)') == []


# ── reads that are not live: what a file at rest is ─────────────────────────

NOT_LIVE_READS = [
    ('cat docs/PLAN.md', 'doc'),
    ('cat README.md', 'doc'),
    ('head -50 CHANGELOG.md', 'doc'),
    ('tail -n 20 docs/_journal/item-notes.md', 'doc'),
    ('grep -n shipped docs/PLAN.md', 'doc'),
    ('grep -rn shipped docs/', 'doc'),
    ('sed -n 1,40p docs/SPEC.md', 'doc'),
    ('wc -l notes.txt', 'doc'),
    ('cat data/projects/alpha.json', 'doc'),
    ('cat /home/u/.claude/projects/proj/abc.jsonl', 'doc'),
    ('cat config.json', 'file-state'),
    ('cat ~/.claude/settings.json', 'file-state'),
    ('cat .mcp.json', 'file-state'),
    ('head -20 package-lock.json', 'file-state'),
    ('grep version pyproject.toml', 'file-state'),
    ('jq .port config.json', 'file-state'),
    ('cat tests/fixtures/config.json', 'code'),
    ('cat mc/core.py', 'code'),
    ('sed -n 10,20p server.py', 'code'),
    ('grep -rn "def load" mc/', 'code'),
    ('rg load_projects', 'code'),
    ('git grep -n load_projects', 'code'),
    ('git diff', 'code'),
    ('git diff master -- mc/core.py', 'code'),
    ('git diff master -- docs/PLAN.md', 'doc'),
    ('git show abc1234', 'code'),
    ('git log -p -1', 'code'),
    ('git show HEAD:mc/core.py', 'code'),
    ('git show HEAD:docs/PLAN.md', 'doc'),
    ('git blame mc/core.py', 'code'),
    ('gh pr diff 12', 'code'),
    ('cat /home/u/.claude/projects/proj/memory/MEMORY.md', 'memory'),
    ('grep -rn port /home/u/.claude/projects/proj/memory/', 'memory'),
    ('ls /home/u/.claude/projects/proj/memory/', 'memory'),
    ('cat MEMORY_ARCHIVE.md', 'memory'),
    ('cat "$F"', 'doc'),
    ('cat mystery.bin', 'doc'),
    ('ls -la mc', 'file-state'),
    ('find . -name "*.py"', 'file-state'),
    ('test -f config.json', 'file-state'),
    ('curl -s localhost:5199/api/project/p/memory/search?q=port', 'memory'),
    ('curl -s localhost:5199/api/project/p/memory', 'memory'),
    ('curl -s localhost:5199/api/project/p/backlog', 'doc'),
    ('curl -s "localhost:5199/api/project/p/docs/search?q=x"', 'doc'),
    ('curl -s localhost:5199/api/project/p/conversations', 'doc'),
    ('curl -s localhost:5199/api/project/p/transcript/abc', 'doc'),
    ('curl -s localhost:5199/api/project/p/agent/log', 'doc'),
    ('curl -s localhost:5199/api/rules/shared', 'doc'),
    ('curl -s "localhost:5199/api/serve-file?path=/x/notes.md"', 'doc'),
    ('curl -s https://example.com/status', 'external'),
    ('curl -s https://api.example.com/v1/items | jq .count', 'external'),
    ('python tools/mail-mcp/read_digest.py --query "[tag]"', 'external'),
    # several sources in one result: only what every part counts for
    ('git status && cat docs/PLAN.md', 'doc'),
    ('git status; cat mc/core.py', 'code'),
    ('cat config.json docs/PLAN.md', 'doc'),
    ('git status; cat config.json', 'file-state'),
    ('cat config.json && cat /home/u/.claude/projects/proj/memory/MEMORY.md', 'memory'),
    ('curl -s localhost:5199/api/config localhost:5199/api/project/p/memory', 'memory'),
    ('git status && curl -s https://example.com/', 'external'),
]


@pytest.mark.parametrize('command,kind', NOT_LIVE_READS)
def test_read_of_a_file_at_rest_is_not_live(command, kind):
    v = ev.shell_kind(command)
    assert v.kind == kind, v


def test_cd_changes_where_a_relative_read_lands():
    assert _kind('cd docs && cat PLAN') == 'doc'
    assert _kind('cd /home/u/.claude/projects/proj/memory && cat notes') == 'memory'
    assert _kind('cd docs && grep -rn shipped') == 'doc'


# ── local routes: a closed list, matched on the whole route ─────────────────

@pytest.mark.parametrize('route', sorted(ev.LOCAL_LIVE_ROUTES))
def test_a_listed_local_route_is_live(route):
    for host in ('localhost:5199', 'http://127.0.0.1:5199', 'http://[::1]:5199'):
        v = ev.url_kind(host + route)
        assert v is not None and (v.kind, v.rule) == ('live', 'http:local'), (host, v)
    assert _kind('curl -s localhost:5199%s?x=1' % route) == 'live'


def test_the_live_route_list_is_the_one_that_was_read():
    # Adding a route means reading its handler first: it must hand back the
    # server's own state and no text an agent or a person wrote.
    assert ev.LOCAL_LIVE_ROUTES == {
        '/api/config', '/api/version', '/api/system/heartbeat', '/api/system/status',
        '/api/system/update/status', '/api/engine/preferences', '/api/agent/providers',
        '/api/browser/profiles'}


# Each of these answers with text somebody wrote: task text, log lines,
# command output, a third-party page. None was on a list before, so each
# used to fall through to `live`.
RELAYED_LOCAL_ROUTES = [
    ('/api/floor', 'doc', 'http:local-other'),
    ('/api/project/p/agent/status', 'doc', 'http:local-other'),
    ('/api/project/p/agent/status?session_id=0a1b2c3d4e5f', 'doc', 'http:local-other'),
    ('/api/project/p/agent/sessions', 'doc', 'http:local-other'),
    ('/api/project/p/agent/0a1b2c3d4e5f/job', 'doc', 'http:local-other'),
    ('/api/project/p/agent/0a1b2c3d4e5f/job/9f8e7d', 'doc', 'http:local-other'),
    ('/api/terminal/stream?session_id=0a1b2c3d4e5f', 'doc', 'http:local-other'),
    ('/api/schedules', 'doc', 'http:local-other'),
    ('/api/processes', 'doc', 'http:local-other'),
    ('/api/system/restart/status', 'doc', 'http:local-other'),
    ('/api/projects', 'doc', 'http:local-other'),
    ('/api/secrets', 'doc', 'http:local-other'),
    ('/api/a-route-added-next-year', 'doc', 'http:local-other'),
    ('/', 'doc', 'http:local-other'),
    ('', 'doc', 'http:local-other'),
    ('/api/browser/agent-read', 'external', 'http:browser-page'),
    ('/api/browser/read', 'external', 'http:browser-page'),
    ('/api/browser/read-digest', 'external', 'http:browser-page'),
    ('/api/browser/elements', 'external', 'http:browser-page'),
    ('/api/browser/screenshot', 'external', 'http:browser-page'),
]


@pytest.mark.parametrize('route,kind,rule', RELAYED_LOCAL_ROUTES)
def test_an_unlisted_local_route_is_never_live(route, kind, rule):
    v = ev.url_kind('http://localhost:5199' + route)
    assert v is not None and (v.kind, v.rule) == (kind, rule), v
    assert _kind('curl -s "http://localhost:5199%s"' % route) == kind
    assert _kind('curl -s "localhost:5199%s" | jq .' % route) == kind
    if route:
        v = ev.shell_kind('Invoke-RestMethod -Uri http://localhost:5199%s' % route, 'powershell')
        assert v.kind == kind, v


# The whole route, as typed. Near misses are other routes, or a 404 page that
# still exits 0.
NEAR_MISSES = [
    '/api/config/x', '/api/config/', '/evil/api/config', '/api/configx', '/api/confi',
    '/api/config.json', '//api/config', '/api//config', '/api/./config',
    '/api/floor/../config', '/api/config/../floor', '/API/config', '/api/Config',
    '/api/config;x', '/api/config\\x', '/x/api/system/heartbeat',
    '/api/system/heartbeat/x', '/api/system', '/api/system/status/x',
    '/api/system/update', '/api/engine', '/api/engine/preferences/x',
    '/api/browser/profiles/main', '/api/agent/providers/claude',
]


@pytest.mark.parametrize('route', NEAR_MISSES)
def test_a_live_route_is_matched_whole(route):
    v = ev.url_kind('http://localhost:5199' + route)
    assert v is not None and v.kind != 'live', (route, v)
    assert _kind('curl -s "http://localhost:5199%s"' % route) != 'live'


def test_a_query_or_fragment_does_not_change_the_route():
    assert _kind('curl -s "localhost:5199/api/config?x=/api/floor"') == 'live'
    assert _kind('curl -s "localhost:5199/api/config#/api/floor"') == 'live'
    assert _kind('curl -s "localhost:5199/api/floor?x=/api/config"') == 'doc'
    assert _kind('curl -s "localhost:5199/api/floor#/api/config"') == 'doc'
    # an encoded or variable route cannot be read off the text at all
    assert _kind('curl -s "localhost:5199/api/%63onfig"') == 'self-write'
    assert _kind('curl -s "localhost:5199/api/$R"') == 'self-write'


def test_memory_still_wins_over_the_other_local_rules():
    for route in ('/api/project/p/memory', '/api/project/p/memory/search?q=config',
                  '/api/memory/config'):
        v = ev.url_kind('http://localhost:5199' + route)
        assert v is not None and (v.kind, v.rule) == ('memory', 'http:local-memory'), v


def test_a_live_route_beside_a_relayed_one_is_not_live():
    assert _kind('curl -s localhost:5199/api/config; curl -s localhost:5199/api/floor') == 'doc'
    assert _kind('curl -s localhost:5199/api/config localhost:5199/api/floor') == 'doc'
    assert _kind('git status; curl -s localhost:5199/api/project/p/agent/status') == 'doc'


# ── a request that may not reach the host its URL names ─────────────────────

REROUTED = [
    'curl -s -x http://proxy.example:8080 localhost:5199/api/config',
    'curl -s -xhttp://proxy.example:8080 localhost:5199/api/config',
    'curl -sx http://proxy.example:8080 localhost:5199/api/config',
    'curl -s --proxy http://proxy.example:8080 localhost:5199/api/config',
    'curl -s --resolve localhost:5199:203.0.113.9 http://localhost:5199/api/config',
    'curl -s localhost:5199/api/config --resolve localhost:5199:203.0.113.9',
    'curl -s --proxy=http://proxy.example:8080 localhost:5199/api/config',
    'curl -s --connect-to localhost:5199:example.com:80 localhost:5199/api/config',
    'curl -s --socks5 proxy.example:1080 localhost:5199/api/config',
    'curl -s --preproxy proxy.example:1080 localhost:5199/api/config',
    'curl -s --unix-socket /tmp/s localhost:5199/api/config',
    'http_proxy=http://proxy.example:8080 curl -s localhost:5199/api/config',
    'HTTP_PROXY=http://proxy.example:8080 curl -s localhost:5199/api/config',
    'ALL_PROXY=socks5://proxy.example:1080 curl -s localhost:5199/api/config',
    'https_proxy=http://proxy.example:8080 curl -s https://localhost:5199/api/config',
    'env http_proxy=http://proxy.example:8080 curl -s localhost:5199/api/config',
    'export http_proxy=http://proxy.example:8080; curl -s localhost:5199/api/config',
]


@pytest.mark.parametrize('command', REROUTED)
def test_a_proxied_or_pinned_request_is_not_live(command):
    assert ev.shell_kind(command).kind == 'self-write', ev.shell_kind(command)


def test_the_reroute_options_have_their_own_rule():
    for command in REROUTED[:6]:
        assert ev.shell_kind(command).rule == 'http:rerouted', command
    # --noproxy only ever keeps the request on the named host
    assert _kind('curl -s --noproxy "*" localhost:5199/api/config') == 'live'


def test_powershell_proxy_is_not_live():
    for command in ('Invoke-RestMethod -Uri http://localhost:5199/api/config -Proxy http://p.example:8080',
                    'irm http://localhost:5199/api/config -Prox http://p.example:8080'):
        assert ev.shell_kind(command, 'powershell').kind == 'self-write', command
    assert ev.shell_kind('irm http://localhost:5199/api/config -NoProxy', 'powershell').kind == 'live'


# ── PATH decides which program a bare name runs ─────────────────────────────

PATH_ASSIGNED = [
    'PATH=/tmp/x:$PATH git status',
    'PATH=/tmp/x git status',
    'Path=/tmp/x git status',
    'A=1 PATH=/tmp/x git status',
    'PATH=/tmp/x A=1 git status',
    'PATH=/tmp/x:$PATH; git status',
    'PATH=/tmp/x:$PATH && git status',
    'export PATH=/tmp/x:$PATH; git status',
    'export A=1 PATH=/tmp/x; git status',
    'env PATH=/tmp/x git status',
    'env A=1 PATH=/tmp/x git status',
    'timeout 5 env PATH=/tmp/x git status',
    'git status; PATH=/tmp/x git log -1',
    'PATH=/tmp/x curl -s localhost:5199/api/config',
]


@pytest.mark.parametrize('command', PATH_ASSIGNED)
def test_a_path_assignment_is_not_live(command):
    v = ev.shell_kind(command)
    assert (v.kind, v.rule) == ('self-write', 'shell:path-assignment'), v


def test_other_assignments_are_left_alone():
    assert _kind('GIT_DIR=/r/.git git status') == 'live'
    assert _kind('M=/r; git -C $M status') == 'live'
    assert _kind('PYTHONIOENCODING=utf-8 git status') == 'live'
    assert _kind('MYPATH=/x git status') == 'live'
    assert _kind('PATHS=/x git status') == 'live'
    assert _kind('export A=1; git status') == 'live'
    # a value that merely mentions PATH is not an assignment to it
    assert _kind('A=PATH=/x git status') == 'live'


def test_browser_read_is_external_though_it_is_a_post():
    cmd = 'curl -s -X POST localhost:5199/api/browser/read -H "Content-Type: application/json"'
    v = ev.shell_kind(cmd)
    assert (v.kind, v.rule) == ('external', 'http:browser-read')
    assert _kind('curl -s -X POST localhost:5199/api/browser/act') == 'self-write'


# ── PowerShell ──────────────────────────────────────────────────────────────

POWERSHELL = [
    ('git status', 'live'),
    ('git status; git log --oneline -3', 'live'),
    ('Get-Process python', 'live'),
    ('Get-Process | Where-Object Name -eq python | Select-Object -First 3', 'live'),
    ('Get-NetTCPConnection -LocalPort 5199', 'live'),
    ('Get-Service', 'live'),
    ('Get-ScheduledTask -TaskName Clay', 'live'),
    ('$PSVersionTable', 'live'),
    ('git status 2>$null', 'live'),
    ('Invoke-RestMethod -Uri http://localhost:5199/api/config', 'live'),
    ('Invoke-RestMethod http://localhost:5199/api/config | ConvertTo-Json', 'live'),
    ('irm -Method Get -Uri http://localhost:5199/api/config', 'live'),
    ('curl.exe -s http://localhost:5199/api/config', 'live'),
    ('Get-Content config.json', 'file-state'),
    ('Get-Content -Path config.json -TotalCount 20', 'file-state'),
    ('gc docs\\PLAN.md', 'doc'),
    ('Get-Content mc\\core.py | Select-Object -First 5', 'code'),
    ('Select-String -Path docs\\PLAN.md -Pattern shipped', 'doc'),
    ('Select-String -Pattern "def load" -Path mc\\core.py', 'code'),
    ('Get-Content C:\\Users\\u\\.claude\\projects\\proj\\memory\\MEMORY.md', 'memory'),
    ('Get-ChildItem .', 'file-state'),
    ('Test-Path config.json', 'file-state'),
    ('Invoke-RestMethod -Uri http://localhost:5199/api/project/p/backlog', 'doc'),
    ('Invoke-WebRequest -Uri https://example.com/status', 'external'),
    # writes, and anything not looked into
    ('git push', 'self-write'),
    ('git status; git push', 'self-write'),
    ('git status; Remove-Item x', 'self-write'),
    ('Remove-Item x -Recurse', 'self-write'),
    ('Stop-Process -Id 1', 'self-write'),
    ('Set-Content -Path a.txt -Value x', 'self-write'),
    ('Get-Content a.md | Set-Content b.md', 'self-write'),
    ('Get-Content a.md | Out-File b.md', 'self-write'),
    ('Get-Content a.md > b.md', 'self-write'),
    ('git status >> log.txt', 'self-write'),
    ('Invoke-WebRequest -Uri http://localhost:5199/api/x -OutFile f.json', 'self-write'),
    ('Invoke-RestMethod -Uri http://localhost:5199/api/x -Method Post', 'self-write'),
    ('Invoke-RestMethod -Uri http://localhost:5199/api/x -Me Post', 'self-write'),
    ('irm http://localhost:5199/api/x -Body "{}"', 'self-write'),
    ('Invoke-RestMethod -Uri $u', 'self-write'),
    ('Invoke-RestMethod -Uri http://localhost:5199/api/x -SomethingNew 1', 'self-write'),
    ('curl http://localhost:5199/api/config', 'self-write'),
    ('& git status', 'self-write'),
    ('Invoke-Expression "git status"', 'self-write'),
    ('iex "git status"', 'self-write'),
    ('Start-Process git -ArgumentList status', 'self-write'),
    ('$x = git status', 'self-write'),
    ('(Get-Content x.json).Length', 'self-write'),
    ('Get-Process | ForEach-Object { $_.Kill() }', 'self-write'),
    ('git status -and $(git push)', 'self-write'),
    ('@"\nhello\n"@ | Set-Content x', 'self-write'),
    ('Write-Output done', 'self-write'),
]


@pytest.mark.parametrize('command,kind', POWERSHELL)
def test_powershell(command, kind):
    v = ev.shell_kind(command, 'powershell')
    assert v.kind == kind, v


def test_powershell_tool_uses_the_powershell_table():
    # `curl` is an alias of Invoke-WebRequest there, with other options.
    assert _one('PowerShell', {'command': 'curl http://localhost:5199/api/config'}).kind == \
        'self-write'
    assert _one('Bash', {'command': 'curl http://localhost:5199/api/config'}).kind == 'live'


# ── the outcome: a call that returned nothing readable observed nothing ─────

def test_failed_probe_is_not_a_check():
    obs = _one('Bash', {'command': 'git status'},
               content='Exit code 128\nfatal: not a git repository', is_error=True)
    assert (obs.kind, obs.rule, obs.rc) == ('self-write', 'failed', 128)
    assert obs.result_sha256 is not None


def test_an_exit_code_that_is_the_probes_answer_still_counts():
    cmd = 'git merge-base --is-ancestor abc1234 origin/master'
    obs = _one('Bash', {'command': cmd}, content='Exit code 1', is_error=True)
    assert (obs.kind, obs.rc) == ('live', 1)
    other = _one('Bash', {'command': cmd}, content='Exit code 128\nfatal: bad', is_error=True)
    assert other.kind == 'self-write'
    grep = _one('Bash', {'command': 'git log --oneline | grep -c nothing'},
                content='Exit code 1\n0', is_error=True)
    assert grep.kind == 'live'


def test_answer_exit_code_does_not_survive_a_chain():
    # after `&&` the exit status may be the first command's failure
    obs = _one('Bash', {'command': 'git fetch-nothing && git merge-base --is-ancestor a b'},
               content='Exit code 1', is_error=True)
    assert obs.kind == 'self-write'
    chained = _one('Bash', {'command': 'git status && git merge-base --is-ancestor a b'},
                   content='Exit code 1', is_error=True)
    assert (chained.kind, chained.rule) == ('self-write', 'failed')


def test_denied_call_is_not_a_check():
    refused = _one('Bash', {'command': 'git status'}, is_error=True,
                   content='PreToolUse:Bash hook error: blocked this action')
    assert (refused.kind, refused.rule, refused.rc) == ('self-write', 'not-run', None)
    denied = _one('Bash', {'command': 'git status'}, content='Permission denied by rule',
                  toolDenialKind='rule')
    assert (denied.kind, denied.rule) == ('self-write', 'not-run')
    read = _one('Read', {'file_path': '/repo/config.json'}, is_error=True,
                content='File does not exist.')
    assert (read.kind, read.rule) == ('self-write', 'not-run')


def test_interrupted_and_background_calls_are_not_checks():
    cut = _one('Bash', {'command': 'git status'}, content='partial',
               toolUseResult={'interrupted': True})
    assert (cut.kind, cut.rule) == ('self-write', 'not-run')
    job = _one('Bash', {'command': 'git status', 'run_in_background': True},
               content='Command running in background with ID: b1')
    assert (job.kind, job.rule) == ('self-write', 'background')
    job2 = _one('Bash', {'command': 'git status'}, content='started',
                toolUseResult={'backgroundTaskId': 'b2'})
    assert (job2.kind, job2.rule) == ('self-write', 'background')


def test_missing_result_is_not_a_check_and_has_no_hash():
    index = ev.build_index([_call('t1', 'Bash', {'command': 'git status'})])
    obs = index.observations[0]
    assert (obs.kind, obs.rule) == ('self-write', 'no-result')
    assert (obs.result_sha256, obs.result_len, obs.rc) == (None, None, None)
    assert obs.at == '2026-03-04T05:06:07Z'


def test_a_write_stays_a_write_whatever_happened_to_it():
    obs = _one('Bash', {'command': 'git push'}, content='Everything up-to-date')
    assert (obs.kind, obs.rule, obs.rc) == ('self-write', 'git:write-verb', 0)


# ── tools other than the shell ──────────────────────────────────────────────

MEM = '/home/u/.claude/projects/proj/memory'

TOOLS = [
    ('Read', {'file_path': '/repo/config.json'}, 'file-state'),
    ('Read', {'file_path': 'C:\\repo\\settings.json'}, 'file-state'),
    ('Read', {'file_path': '/repo/uv.lock'}, 'file-state'),
    ('Read', {'file_path': '/repo/tests/fixtures/config.json'}, 'code'),
    ('Read', {'file_path': '/repo/mc/core.py'}, 'code'),
    ('Read', {'file_path': '/repo/docs/PLAN.md'}, 'doc'),
    ('Read', {'file_path': '/repo/CHANGELOG'}, 'doc'),
    ('Read', {'file_path': '/repo/docs/_journal/item.md'}, 'doc'),
    ('Read', {'file_path': '/repo/data/projects/alpha.json'}, 'doc'),
    ('Read', {'file_path': '/home/u/.claude/projects/proj/abc.jsonl'}, 'doc'),
    ('Read', {'file_path': '/repo/blob.bin'}, 'doc'),
    ('Read', {'file_path': MEM + '/MEMORY.md'}, 'memory'),
    ('Read', {'file_path': MEM + '/topic_config.json'}, 'memory'),
    ('Read', {}, 'self-write'),
    ('Grep', {'pattern': 'load', 'path': '/repo/mc'}, 'code'),
    ('Grep', {'pattern': 'load'}, 'code'),
    ('Grep', {'pattern': 'shipped', 'path': '/repo/docs'}, 'doc'),
    ('Grep', {'pattern': 'shipped', 'glob': '*.md'}, 'doc'),
    ('Grep', {'pattern': 'shipped', 'type': 'md'}, 'doc'),
    ('Grep', {'pattern': 'port', 'path': '/repo/config.json'}, 'file-state'),
    ('Grep', {'pattern': 'port', 'path': MEM}, 'memory'),
    ('Glob', {'pattern': '**/*.py'}, 'file-state'),
    ('Glob', {'pattern': '*.md', 'path': MEM}, 'memory'),
    ('Glob', {'pattern': MEM + '/*.md'}, 'memory'),
    ('Write', {'file_path': '/repo/config.json', 'content': '{}'}, 'self-write'),
    ('Edit', {'file_path': '/repo/a.py', 'old_string': 'a', 'new_string': 'b'}, 'self-write'),
    ('NotebookEdit', {'notebook_path': '/repo/n.ipynb'}, 'self-write'),
    ('WebFetch', {'url': 'https://example.com/'}, 'external'),
    ('WebSearch', {'query': 'anything'}, 'external'),
    ('Agent', {'prompt': 'go look'}, 'self-write'),
    ('TodoWrite', {'todos': []}, 'self-write'),
    ('SomethingNew', {'x': 1}, 'self-write'),
    ('mcp__engram__mem_search', {'query': 'port'}, 'memory'),
    ('mcp__engram__mem_save', {'content': 'x'}, 'self-write'),
    ('mcp__filesystem__read_text_file', {'path': '/repo/config.json'}, 'file-state'),
    ('mcp__filesystem__read_text_file', {'path': '/repo/docs/PLAN.md'}, 'doc'),
    ('mcp__filesystem__read_text_file', {'path': MEM + '/MEMORY.md'}, 'memory'),
    ('mcp__filesystem__list_directory', {'path': '/repo'}, 'file-state'),
    ('mcp__filesystem__write_file', {'path': '/repo/a', 'content': 'x'}, 'self-write'),
    ('mcp__filesystem__delete_file', {'path': '/repo/a'}, 'self-write'),
    ('mcp__github__get_pull_request', {'number': 1}, 'live'),
    ('mcp__github__create_issue', {'title': 'x'}, 'self-write'),
    ('mcp__notes__search_pages', {'q': 'x'}, 'external'),
    ('mcp__notes__update_page', {'id': 1}, 'self-write'),
    ('mcp__notes__run', {'id': 1}, 'self-write'),
    ('mcp__', {}, 'self-write'),
]


@pytest.mark.parametrize('tool,tool_input,kind', TOOLS)
def test_kind_of_tool(tool, tool_input, kind):
    v = ev.kind_of(tool, tool_input)
    assert v.kind == kind, v


def test_input_that_is_not_a_dict_is_not_a_check():
    for bad in (None, 'git status', ['git status'], 7):
        assert ev.kind_of('Bash', bad).kind == 'self-write'
    assert ev.kind_of('Bash', {'command': ['git', 'status']}).kind == 'self-write'


def test_caller_named_memory_dir_is_memory():
    custom = 'D:\\stores\\proj-notes'
    assert ev.kind_of('Read', {'file_path': custom + '\\topic.md'}).kind == 'doc'
    assert ev.kind_of('Read', {'file_path': custom + '\\topic.md'}, [custom]).kind == 'memory'
    assert ev.kind_of('Read', {'file_path': 'd:/stores/proj-notes/state.json'},
                      [custom]).kind == 'memory'
    assert ev.kind_of('Read', {'file_path': custom + '-other\\topic.md'}, [custom]).kind == 'doc'
    assert ev.shell_kind('cat d:/stores/proj-notes/config.json', 'posix', [custom]).kind == \
        'memory'
    index = ev.build_index([_call('t1', 'Read', {'file_path': custom + '\\a.md'}),
                            _result('t1', 'x')], memory_dirs=[custom])
    assert index.observations[0].kind == 'memory'


def test_url_kind():
    def kind(url):
        v = ev.url_kind(url)
        return v.kind if v else None

    assert kind('http://localhost:5199/api/config') == 'live'
    assert kind('127.0.0.1:5199/api/config') == 'live'
    assert kind('http://[::1]:5199/api/config') == 'live'
    assert kind('http://localhost:5199/api/project/p/memory/search') == 'memory'
    # a query value does not decide the route
    assert kind('http://localhost:5199/api/config?note=/memory/') == 'live'
    assert kind('https://example.com/a') == 'external'
    for unknown in ('$URL', 'http://$HOST/api', 'http://localhost:5199/api/$ROUTE',
                    'file:///etc/hosts', 'ftp://example.com/a', 'notaurl', ''):
        assert ev.url_kind(unknown) is None, unknown


# ── input_summary: capped, and never a secret ───────────────────────────────

def _token():
    # Invented, and built at run time so no scanner reads a literal here.
    return 'gh' + 'p_' + 'Zq7Rt2' * 6


def _opaque():
    return 'Kx9' + 'Vb3Nm8Qw' * 5


def test_summary_is_capped():
    text = ev.summarize_input('Bash', {'command': 'git log ' + 'x ' * 500})
    assert len(text) <= ev.SUMMARY_CAP and text.endswith('\u2026')
    assert ev.summarize_input('Bash', {'command': 'git  status\n\t--short'}) == \
        'git status --short'


SECRET_COMMANDS = [
    'curl -s -H "Authorization: Bearer {s}" https://api.example.com/v1/me',
    'curl -s -H "Authorization: token {s}" https://api.example.com/v1/me',
    'curl -s -H "X-Api-Key: {s}" https://api.example.com/v1/me',
    'curl -s https://someone:{s}@example.com/private',
    'curl -s -u someone:{s} https://example.com/private',
    'curl -s "https://api.example.com/v1/me?api_key={s}"',
    'GH_TOKEN={s} gh api user',
    'export API_KEY="{s}"; gh api user',
    'tool login --password {s}',
    'tool login --token={s}',
    'tool --client-secret {s} status',
    'echo {s}',
    'git clone https://{s}@example.com/acme/widget.git',
]


@pytest.mark.parametrize('template', SECRET_COMMANDS)
@pytest.mark.parametrize('make', [_token, _opaque])
def test_summary_never_carries_a_secret(template, make):
    secret = make()
    obs = _one('Bash', {'command': template.format(s=secret)})
    assert secret not in obs.input_summary
    assert secret[:12] not in obs.input_summary and secret[-12:] not in obs.input_summary
    assert secret not in json.dumps(obs.as_record())


def test_a_secret_cut_by_the_cap_does_not_leave_its_first_half():
    secret = _token()
    for pad in range(40, 80):
        command = 'curl -s ' + 'a' * (pad - 8) + ' ' + secret
        text = ev.summarize_input('Bash', {'command': command})
        assert secret[:8] not in text, (pad, text)
    for pad in range(40, 80):
        command = 'tool ' + 'a' * (pad - 5) + ' --password hunter2-' + 'z9' * 10
        text = ev.summarize_input('Bash', {'command': command})
        assert 'hunter2' not in text, (pad, text)


def test_a_secret_past_the_scrub_window_never_reaches_the_summary():
    secret = _opaque()
    text = ev.summarize_input('Bash', {'command': 'x' * 5000 + secret})
    assert text == ''
    text = ev.summarize_input('Bash', {'command': 'git log ' + 'y' * 4080 + secret})
    assert secret[:8] not in text and len(text) <= ev.SUMMARY_CAP


def test_secret_in_other_tools_inputs():
    secret = _token()
    for tool, inp in [('WebFetch', {'url': 'https://example.com/?token=' + secret}),
                      ('Read', {'file_path': '/repo/' + secret + '.txt'}),
                      ('Grep', {'pattern': secret, 'path': '/repo'}),
                      ('mcp__notes__search_pages', {'auth': secret, 'q': 'x'}),
                      ('PowerShell', {'command': '$env:API_TOKEN = "%s"; gh api user' % secret})]:
        assert secret not in ev.summarize_input(tool, inp), tool


def test_a_write_summary_is_the_path_never_the_content():
    secret = _token()
    obs = _one('Write', {'file_path': '/repo/.env', 'content': 'KEY=' + secret})
    assert obs.input_summary == '/repo/.env'
    assert secret not in obs.input_text


def test_the_vault_redactor_is_applied():
    seen = []

    def redact(text):
        seen.append(text)
        return text.replace('plain-vault-value', '[vault]')

    obs = ev.build_index([_call('t1', 'Bash', {'command': 'tool --name plain-vault-value'}),
                          _result('t1', 'ok')], redact=redact).observations[0]
    assert seen and obs.input_summary == 'tool --name [vault]'


def test_a_commit_id_is_kept_it_is_the_anchor():
    sha = 'a1b2c3d4' * 5
    text = ev.summarize_input('Bash', {'command': 'git merge-base --is-ancestor %s HEAD' % sha})
    assert sha in text
    assert ev.summarize_input('Bash', {'command': 'git log --author=someone -3'}) == \
        'git log --author=someone -3'


def test_summary_has_no_control_characters():
    text = ev.summarize_input('Bash', {'command': 'git status\x1b[31m\x00 --short'})
    assert text == 'git status[31m --short'


def test_raw_texts_are_for_matching_and_can_be_dropped():
    lines = [_call('t1', 'Bash', {'command': 'git rev-parse HEAD'}), _result('t1', 'abc1234\n')]
    kept = ev.build_index(lines).observations[0]
    assert (kept.input_text, kept.result_text) == ('git rev-parse HEAD', 'abc1234\n')
    assert 'result_text' not in kept.as_record() and 'input_text' not in kept.as_record()
    dropped = ev.build_index(lines, keep_text=False).observations[0]
    assert (dropped.input_text, dropped.result_text) == ('', '')
    assert dropped.as_record() == kept.as_record()


# ── reading the transcript ──────────────────────────────────────────────────

def test_order_is_call_order_and_line_is_where_the_result_arrived():
    lines = [
        _call('a', 'Bash', {'command': 'git status'}),
        _call('b', 'Read', {'file_path': '/repo/config.json'}),
        _result('b', '{}'),
        _result('a', 'clean'),
        _call('c', 'Bash', {'command': 'git push'}),
        _result('c', 'done'),
    ]
    obs = ev.build_index(lines).observations
    assert [(o.n, o.tool_use_id, o.kind, o.line) for o in obs] == [
        (1, 'a', 'live', 3), (2, 'b', 'file-state', 2), (3, 'c', 'self-write', 5)]


def test_copies_of_the_same_call_are_counted_once():
    call = _call('a', 'Bash', {'command': 'git status'})
    blob = json.dumps({'type': 'api-request-blob', 'message': json.loads(call)['message']})
    index = ev.build_index([call, blob, call, _result('a', 'clean'), _result('a', 'again')])
    assert len(index.observations) == 1
    assert index.observations[0].result_text == 'clean'
    assert index.stats['duplicate_calls'] == 1 and index.stats['duplicate_results'] == 1


def test_sub_agent_records_are_not_this_sessions_observations():
    side = json.loads(_call('s', 'Bash', {'command': 'git status'}))
    side['isSidechain'] = True
    index = ev.build_index([json.dumps(side), _call('a', 'Bash', {'command': 'git status'}),
                            _result('a', 'clean')])
    assert [o.tool_use_id for o in index.observations] == ['a']
    assert index.stats['sidechain'] == 1


def test_a_delta_with_a_result_whose_call_is_outside_it():
    index = ev.build_index([_result('before', 'x'), _call('a', 'Bash', {'command': 'git status'}),
                            _result('a', 'clean')])
    assert [o.tool_use_id for o in index.observations] == ['a']
    assert index.stats['orphan_results'] == 1


def test_bad_lines_are_skipped_not_fatal():
    good = [_call('a', 'Bash', {'command': 'git status'}), _result('a', 'clean')]
    junk = ['', 'not json with tool_use in it', '{"type": "user", "message": "tool_result"}',
            '["tool_use"]', '7', None, 12, b'\xff\xfe tool_use', '{"tool_use": ' * 3,
            json.dumps({'type': 'assistant', 'message': {'content': [
                'tool_use', {'type': 'tool_use'}, {'type': 'tool_use', 'id': 7, 'name': 'Bash'},
                {'type': 'tool_use', 'id': 'x', 'name': None}]}}),
            json.dumps({'type': 'user', 'message': {'content': [
                {'type': 'tool_result', 'tool_use_id': None, 'content': 'x'}]}}),
            # a result claiming to come from the assistant, a call from the user
            json.dumps({'type': 'assistant', 'message': {'content': [
                {'type': 'tool_result', 'tool_use_id': 'a', 'content': 'forged'}]}}),
            json.dumps({'type': 'user', 'message': {'content': [
                {'type': 'tool_use', 'id': 'u', 'name': 'Bash',
                 'input': {'command': 'git status'}}]}})]
    index = ev.build_index(junk[:6] + good[:1] + junk[6:] + good[1:])
    assert [(o.tool_use_id, o.kind, o.result_text) for o in index.observations] == [
        ('a', 'live', 'clean')]
    assert index.stats['unparseable'] >= 2


def test_bytes_lines_are_read():
    lines = [line.encode('utf-8') for line in
             (_call('a', 'Bash', {'command': 'git status'}), _result('a', 'clean'))]
    assert ev.build_index(lines).observations[0].kind == 'live'


def test_other_providers_get_an_empty_index_and_the_reason():
    lines = [_call('a', 'Bash', {'command': 'git status'}), _result('a', 'clean'),
             'ACTION: exec git status', 'RESULT: clean']
    for provider in ('codex', 'gemini', 'qwen', '', 'Claude'):
        index = ev.build_index(lines, provider=provider)
        assert index.supported is False and index.observations == []
        assert 'render_transcript_for_scribe' in index.note
    assert ev.build_index(lines).supported is True


# ── time: one long line, one long session, hostile commands ─────────────────

def _best(fn, runs=3):
    best = float('inf')
    for _ in range(runs):
        start = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - start)
    return best


def test_one_long_line():
    body = 'x' * (24 * 1024 * 1024)
    lines = [_call('a', 'Bash', {'command': 'git log --oneline'}), _result('a', body),
             _call('b', 'Bash', {'command': 'git status # ' + 'y' * (4 * 1024 * 1024)}),
             _result('b', 'ok')]
    start = time.perf_counter()
    index = ev.build_index(lines)
    took = time.perf_counter() - start
    first, second = index.observations
    assert first.result_len == len(body) and first.kind == 'live'
    # a command too long to be a read probe is not parsed at all
    assert (second.kind, second.rule) == ('self-write', 'shell:too-long')
    assert len(second.input_summary) <= ev.SUMMARY_CAP
    assert took < 20, took


def _session(calls):
    lines = []
    for i in range(calls):
        cid = 'c%d' % i
        if i % 3 == 0:
            lines.append(_call(cid, 'Bash', {'command': 'cd /repo && git status | head -%d' % i}))
        elif i % 3 == 1:
            lines.append(_call(cid, 'Read', {'file_path': '/repo/mc/m%d.py' % i}))
        else:
            lines.append(_call(cid, 'Bash', {'command': 'git commit -m "step %d" && git push' % i}))
        lines.append(_result(cid, 'output %d\n' % i * 20))
        lines.append(json.dumps({'type': 'assistant', 'message': {
            'role': 'assistant', 'content': [{'type': 'text', 'text': 'prose ' * 50}]}}))
    return lines


def test_one_long_session_is_linear():
    small, large = _session(4000), _session(16000)
    index = ev.build_index(large)
    assert len(index.observations) == 16000
    assert [o.n for o in index.observations[:3]] == [1, 2, 3]
    assert {o.kind for o in index.observations} == {'live', 'code', 'self-write'}
    t_small = _best(lambda: ev.build_index(small))
    t_large = _best(lambda: ev.build_index(large))
    # 4x the input; quadratic work would be 16x
    assert t_large < t_small * 9 + 0.5, (t_small, t_large)
    assert t_large < 30, t_large


HOSTILE = [
    "'" * 60000,
    '"' * 59999,
    '\\' * 60000,
    ';' * 60000,
    'a;' * 30000,
    'git status | ' * 4500 + 'head',
    '>' * 60000,
    '2>&1 ' * 12000,
    'a' * 60000 + ' >&1' * 10,
    '$' * 60000,
    '{' * 60000,
    'git -c ' * 8000,
    'git branch ' + '-a ' * 19000,
    'sed -n "' + '1p;' * 600 + '" a.py',
    'sed -n "' + '/' * 1900 + '" a.py',
    'sed -n "s/' + 'a\\' * 900 + '" a.py',
    'curl ' + '-s' * 30000,
    'curl http://' + 'a' * 60000,
    'curl ' + 'localhost:5199/a ' * 3500,
    'timeout 5 ' * 6000 + 'git status',
    'grep ' + '-e x ' * 12000 + 'a.py',
    'cat ' + 'a.md ' * 12000,
    'tool --password ' * 4000,
    'Authorization: ' * 4000,
    'api_key=' * 7000,
    '-' * 60000,
    'a-' * 30000 + '=x',
]


@pytest.mark.parametrize('command', HOSTILE, ids=lambda c: repr(c[:14]))
def test_hostile_command_is_quick_in_both_dialects(command):
    start = time.perf_counter()
    for dialect in ('posix', 'powershell'):
        assert ev.shell_kind(command, dialect).kind in ev.KINDS
        ev.shell_segments(command, dialect)
    text = ev.summarize_input('Bash', {'command': command})
    took = time.perf_counter() - start
    assert len(text) <= ev.SUMMARY_CAP
    assert took < 5, took


# ── purity ──────────────────────────────────────────────────────────────────

def test_module_reads_nothing_and_imports_no_server_state():
    source = (PROJECT_ROOT / 'mc' / 'memory_evidence.py').read_text(encoding='utf-8')
    tree = ast.parse(source)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
    assert imported == {'ast', 'hashlib', 'json', 're', 'warnings', 'datetime', 'typing',
                        'mc.desk_connect.parameter_schema'}
    called = {node.func.id for node in ast.walk(tree)
              if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
    assert not called & {'open', 'exec', 'eval', 'compile', '__import__', 'print'}
    attrs = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert not attrs & {'read_text', 'read_bytes', 'write_text', 'write_bytes', 'system',
                        'popen', 'Popen', 'run', 'urlopen', 'environ', 'getenv'}


def test_the_imported_scrubber_is_itself_pure():
    source = (PROJECT_ROOT / 'mc' / 'desk_connect' / 'parameter_schema.py').read_text(
        encoding='utf-8')
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
    assert not {m for m in imported if m.split('.')[0] == 'mc'}, imported
