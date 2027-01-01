"""Memory evidence index (MC-916 U2): what a session actually observed.

`docs/MEMORY_PROVENANCE_SPEC.md` section 5. A memory claim about volatile
state ("abc1234 is on origin/master") is only as good as what the session
checked it against. This module turns one session's raw transcript lines into
the ordered list of OBSERVATIONS: every tool call, what kind of source it
was, and a hash of the result the agent saw.

    index = build_index(lines)            # lines of a Claude .jsonl
    for obs in index.observations:
        obs.kind, obs.rule, obs.as_record()

PURE. No file reads, no model call, no import of server state. The caller
passes the transcript lines, the memory directory and the vault redactor in.

`kind` is decided by the tool and its input alone, from closed tables in this
file. The direction of every doubt is the same: NOT a check. A command this
module does not recognise, cannot parse, or that did not return a result is
`self-write`, the kind that counts for nothing. Every decision carries a
`rule` name; `shell_segments()` shows the rule for each part of a command,
which is where to start when a call is filed wrongly.

What `kind` cannot tell you, so a later unit must not read it in:
  * `live` means the session ran a read probe and saw its output. It does not
    mean the output supports any particular claim.
  * a variable in a command (`cat "$F"`) is read as its own name, so its
    target is unclassified, never guessed.
  * the rule's prefix names the probe family (`git:`, `http:`, `proc:`,
    `fs:`, `pkg:`, `version`). Commit subjects in `git log` are prose.

Only Claude `.jsonl` transcripts are supported. See `UNSUPPORTED_NOTE`.
"""
import ast
import hashlib
import json
import re
import warnings
from datetime import datetime, timezone
from typing import (Any, Callable, Dict, FrozenSet, Iterable, List, NamedTuple,
                    Optional, Sequence, Tuple)

from mc.desk_connect.parameter_schema import TOKEN_PREFIXES

KINDS = ('live', 'file-state', 'code', 'doc', 'memory', 'self-write',
         'external', 'server-event')

# `server-event` is in the spec's table but never comes from a transcript: it
# is a transition the server witnessed itself. Nothing here produces it.

SUMMARY_CAP = 80           # spec 7.2: the only evidence text an agent ever sees
MAX_COMMAND = 64 * 1024    # no read probe is this long; longer is not parsed
_SCRUB_WINDOW = 4096       # how much of an input is scrubbed before the cap
_MAX_DEPTH = 4             # wrappers inside wrappers (timeout env git ...)

SHELL_TOOLS = {'Bash': 'posix', 'PowerShell': 'powershell'}

UNSUPPORTED_NOTE = (
    'Only Claude .jsonl transcripts are indexed. For every other provider the '
    'runtime boundary (render_transcript_for_scribe) gives rendered '
    'ACTION/RESULT text lines: no call ids, no timestamps, no exit status, and '
    'both sides cut to a fixed length. A hash over that is not a hash of what '
    'the agent saw, so the index is empty, not approximate.')


class Verdict(NamedTuple):
    kind: str
    rule: str
    # Exit codes that are this probe's ANSWER, not its failure:
    # `git merge-base --is-ancestor` exits 1 to say "no".
    answers: FrozenSet[int] = frozenset()


class Observation(NamedTuple):
    n: int
    tool_use_id: str
    at: Optional[str]
    tool: str
    input_summary: str
    kind: str
    result_sha256: Optional[str]
    result_len: Optional[int]
    rc: Optional[int]
    # Not part of the stored record (spec 5). `rule` says why the kind is what
    # it is. `line` is the index of the transcript line the result arrived on
    # (the call's own line when there is no result), for spec 6.3 ordering.
    # `input_text` and `result_text` are the raw texts a matcher searches for
    # an anchor (spec 6.1); they are never stored and never shown (PV3).
    rule: str
    line: int
    input_text: str
    result_text: str

    def as_record(self) -> Dict[str, Any]:
        """The spec-5 record, and nothing else."""
        return {'n': self.n, 'tool_use_id': self.tool_use_id, 'at': self.at,
                'tool': self.tool, 'input_summary': self.input_summary,
                'kind': self.kind, 'result_sha256': self.result_sha256,
                'result_len': self.result_len, 'rc': self.rc}


class EvidenceIndex(NamedTuple):
    provider: str
    supported: bool
    note: str
    observations: List[Observation]
    stats: Dict[str, int]


def _write(rule: str) -> Verdict:
    return Verdict('self-write', rule)


_NEUTRAL = 'neutral'   # a segment that observes nothing and changes nothing


# ── paths: what kind of file is this ────────────────────────────────────────

_MEMORY_DIR = re.compile(r'(?:^|/)\.claude/projects/[^/]+/memory(?:/|$)')
_TRANSCRIPT_DIR = re.compile(r'(?:^|/)\.claude/projects/')
_MEMORY_NAMES = frozenset({'memory.md', 'memory_archive.md', 'session_log.md',
                           'provenance.jsonl'})
_DOC_DIRS = frozenset({'docs', 'doc', '_journal'})
_DOC_EXTS = frozenset({'md', 'markdown', 'mdx', 'rst', 'txt', 'adoc', 'pdf',
                       'docx', 'rtf'})
_DOC_STEMS = ('changelog', 'readme', 'license', 'licence', 'notes', 'todo',
              'history', 'contributing', 'authors')
# A project record holds the backlog: items, notes, status. Spec 5 files a
# backlog item as a doc.
_PROJECT_RECORD = re.compile(r'(?:^|/)data/projects/[^/]+\.json$')
# Runtime state and config, by file name. A closed list (spec 5).
_STATE_NAMES = frozenset({
    'config.json', 'settings.json', 'settings.local.json', '.mcp.json',
    '.claude.json', 'package.json', 'package-lock.json', 'yarn.lock',
    'pnpm-lock.yaml', 'uv.lock', 'poetry.lock', 'cargo.lock', 'pipfile.lock',
    'pyproject.toml', 'pyvenv.cfg', 'wrangler.toml', 'cli_update_state.json',
    'mc_child_pids.json'})
_STATE_REQS = re.compile(r'^requirements[\w.-]*\.txt$')
# A config.json under tests/ is a fixture, not this machine's config.
_FIXTURE_DIRS = frozenset({'tests', 'test', 'fixtures', 'fixture', 'examples',
                           'example', 'samples', 'templates', '_scratch'})
_CODE_EXTS = frozenset({
    'py', 'pyi', 'js', 'mjs', 'cjs', 'ts', 'tsx', 'jsx', 'css', 'scss', 'html',
    'htm', 'sh', 'bash', 'zsh', 'ps1', 'psm1', 'bat', 'cmd', 'rs', 'go', 'java',
    'kt', 'swift', 'c', 'h', 'cc', 'cpp', 'hpp', 'cs', 'rb', 'php', 'sql', 'vue',
    'svelte', 'spec', 'gradle', 'xml', 'yml', 'yaml', 'toml', 'ini', 'cfg',
    'mk', 'cmake', 'tf', 'proto', 'lua', 'pl', 'r', 'ipynb'})


def _norm(path: str) -> str:
    p = path.strip().strip('"\'').replace('\\', '/')
    while '//' in p:
        p = p.replace('//', '/')
    return p


def is_memory_path(path: str, memory_dirs: Sequence[str] = ()) -> bool:
    """True when `path` is inside a memory directory: the CLI's own
    `.claude/projects/<x>/memory/`, one the caller names, or one of the
    memory files by name."""
    low = _norm(path).lower()
    if _MEMORY_DIR.search(low) or low.rsplit('/', 1)[-1] in _MEMORY_NAMES:
        return True
    for d in memory_dirs:
        root = _norm(d).lower().rstrip('/')
        if root and (low == root or low.startswith(root + '/')):
            return True
    return False


def path_kind(path: str, memory_dirs: Sequence[str] = ()) -> Verdict:
    """The kind of a FILE read, by its path alone. First rule that fits:

    memory     inside a memory directory
    doc        a session transcript; anything under docs/ that is not source;
               a project record (it holds the backlog)
    file-state a runtime state or config file, by name, outside test fixtures
    doc        a document by extension or name (*.md, CHANGELOG, README)
    code       source, by extension
    doc        anything else: a file at rest that somebody wrote earlier is
               not a live check, whatever it is (rule read:unclassified)
    """
    p = _norm(path)
    low = p.lower()
    if is_memory_path(p, memory_dirs):
        return Verdict('memory', 'read:memory')
    if _TRANSCRIPT_DIR.search(low):
        return Verdict('doc', 'read:transcript')
    parts = low.split('/')
    base = parts[-1]
    dirs = frozenset(parts[:-1])
    ext = base.rsplit('.', 1)[-1] if '.' in base.strip('.') else ''
    if dirs & _DOC_DIRS and ext not in _CODE_EXTS:
        return Verdict('doc', 'read:doc')
    if _PROJECT_RECORD.search(low):
        return Verdict('doc', 'read:project-record')
    if (base in _STATE_NAMES or _STATE_REQS.match(base) or ext in ('lock', 'pid')
            or base.startswith('.env')):
        if dirs & _FIXTURE_DIRS:
            return Verdict('code', 'read:fixture')
        return Verdict('file-state', 'read:state-file')
    if ext in _DOC_EXTS or base.split('.', 1)[0] in _DOC_STEMS:
        return Verdict('doc', 'read:doc')
    if ext in _CODE_EXTS:
        return Verdict('code', 'read:code')
    return Verdict('doc', 'read:unclassified')


def _tree_kind(path: str, memory_dirs: Sequence[str]) -> Verdict:
    """The kind of a search or listing over a directory."""
    low = _norm(path).lower()
    if is_memory_path(low, memory_dirs):
        return Verdict('memory', 'search:memory')
    if _TRANSCRIPT_DIR.search(low) or frozenset(low.split('/')) & _DOC_DIRS:
        return Verdict('doc', 'search:doc')
    return Verdict('code', 'search:code')


def _operand_kind(path: str, memory_dirs: Sequence[str]) -> Verdict:
    """A shell operand may be a file or a directory; nothing here can stat it.
    A name with no extension that no file rule knows is read as a directory."""
    v = path_kind(path, memory_dirs)
    if v.rule == 'read:unclassified':
        base = _norm(path).rsplit('/', 1)[-1]
        if '$' in base or '%' in base:
            return Verdict('doc', 'read:variable')   # the target is not in the text
        if '.' not in base.strip('.') or '*' in base:
            return _tree_kind(path, memory_dirs)
    return v


def _combine(verdicts: Sequence[Verdict]) -> Verdict:
    """One kind for a command whose output mixes several sources. The result
    text cannot be split by source, so the command counts only for what EVERY
    part counts for: memory, then doc, then code (none of which checks a
    volatile claim), then the narrower of what is left."""
    kinds = {v.kind for v in verdicts}
    if len(kinds) == 1:
        return verdicts[0]
    for weak in ('memory', 'doc', 'code'):
        if weak in kinds:
            return Verdict(weak, 'mixed')
    kinds.discard('live')
    if len(kinds) == 1:
        return Verdict(kinds.pop(), 'mixed')
    return Verdict('code', 'mixed')   # file-state with external: no class in common


# ── shell: splitting a command into simple commands ─────────────────────────

class _Bail(Exception):
    """The command uses something this module does not look inside."""

    def __init__(self, rule: str) -> None:
        super().__init__(rule)
        self.rule = rule


_NULL_SINKS = frozenset({'/dev/null', 'nul', '$null', '/dev/stderr',
                         '/dev/stdout', '/dev/tty'})
_OP_BREAK = ' \t\r\n;|&<>()'

# (operator before this segment, its words). The first segment's operator is ''.
_Segments = List[Tuple[str, List[str]]]


class _Builder:
    """Collects words into segments. One per command; both lexers drive it."""

    def __init__(self) -> None:
        self.segs: _Segments = []
        self.words: List[str] = []
        self.buf: List[str] = []
        self.in_word = False
        self.pending = ''

    def add(self, text: str) -> None:
        self.buf.append(text)
        self.in_word = True

    def end_word(self) -> None:
        if self.in_word:
            self.words.append(''.join(self.buf))
            self.buf = []
            self.in_word = False

    def op(self, op: str) -> None:
        self.end_word()
        if self.words:
            self.segs.append((self.pending, self.words))
            self.words = []
            self.pending = op
        elif op != ';' and self.pending in ('', ';') and self.segs:
            self.pending = op   # "a &&\n b": the newline does not end the chain

    def fd_prefix(self, also: str = '') -> None:
        """Before a `>`: a word that is only digits is a file descriptor."""
        word = ''.join(self.buf)
        if self.in_word and (word.isdigit() or (also and word == also)):
            self.buf = []
            self.in_word = False
        else:
            self.end_word()

    def done(self) -> _Segments:
        self.op(';')
        return self.segs


def _redirect(cmd: str, i: int) -> int:
    """`i` is just past a `>`. Returns the index after the redirect when it
    changes nothing on disk (`2>&1`, `>/dev/null`), and bails when it writes."""
    n = len(cmd)
    if i < n and cmd[i] == '>':
        i += 1
    if i < n and cmd[i] == '|':
        i += 1
    if i < n and cmd[i] == '&':
        j = i + 1
        while j < n and (cmd[j].isdigit() or cmd[j] == '-'):
            j += 1
        if j > i + 1 and (j == n or cmd[j] in _OP_BREAK):
            return j
        raise _Bail('shell:redirect')
    while i < n and cmd[i] in ' \t':
        i += 1
    if i < n and cmd[i] in '"\'':
        j = cmd.find(cmd[i], i + 1)
        if j < 0:
            raise _Bail('shell:unbalanced-quote')
        target, i = cmd[i + 1:j], j + 1
    else:
        j = i
        while j < n and cmd[j] not in _OP_BREAK:
            j += 1
        target, i = cmd[i:j], j
    if target.lower() in _NULL_SINKS:
        return i
    raise _Bail('shell:redirect')


def _lex_posix(cmd: str) -> _Segments:
    """Split a POSIX shell command at `;`, `&&`, `||`, `|` and newlines,
    honouring quotes. One pass. Bails on anything that runs or writes outside
    a plain command: substitution, heredoc, a redirect to a file, `&`,
    grouping."""
    b = _Builder()
    i, n = 0, len(cmd)
    while i < n:
        c = cmd[i]
        if c == '\\':
            if i + 1 < n and cmd[i + 1] != '\n':
                b.add(cmd[i + 1])
            i += 2
        elif c == "'":
            j = cmd.find("'", i + 1)
            if j < 0:
                raise _Bail('shell:unbalanced-quote')
            b.add(cmd[i + 1:j])
            i = j + 1
        elif c == '"':
            j = i + 1
            start = j
            while j < n and cmd[j] != '"':
                d = cmd[j]
                if d == '`' or (d == '$' and cmd[j + 1:j + 2] == '('):
                    raise _Bail('shell:substitution')
                if d == '\\' and j + 1 < n:
                    b.add(cmd[start:j])
                    if cmd[j + 1] in '"\\$`':
                        b.add(cmd[j + 1])
                    elif cmd[j + 1] != '\n':
                        b.add(cmd[j:j + 2])
                    j += 2
                    start = j
                    continue
                j += 1
            if j >= n:
                raise _Bail('shell:unbalanced-quote')
            b.add(cmd[start:j])
            i = j + 1
        elif c == '`' or (c == '$' and cmd[i + 1:i + 2] == '('):
            raise _Bail('shell:substitution')
        elif c == '<':
            nxt = cmd[i + 1:i + 2]
            raise _Bail('shell:heredoc' if nxt == '<' else
                        'shell:substitution' if nxt == '(' else 'shell:redirect')
        elif c == '>':
            if cmd[i + 1:i + 2] == '(':
                raise _Bail('shell:substitution')
            b.fd_prefix()
            i = _redirect(cmd, i + 1)
        elif c == '&':
            nxt = cmd[i + 1:i + 2]
            if nxt == '&':
                b.op('&&')
                i += 2
            elif nxt == '>':
                b.end_word()
                i = _redirect(cmd, i + 2)
            else:
                raise _Bail('shell:background')
        elif c == '|':
            nxt = cmd[i + 1:i + 2]
            b.op('||' if nxt == '|' else '|')
            i += 2 if nxt in ('|', '&') else 1
        elif c == ';':
            if cmd[i + 1:i + 2] == ';':
                raise _Bail('shell:grouping')
            b.op(';')
            i += 1
        elif c == '\n':
            b.op(';')
            i += 1
        elif c in ' \t\r':
            b.end_word()
            i += 1
        elif c == '#' and not b.in_word:
            j = cmd.find('\n', i)
            i = n if j < 0 else j
        elif c in '()':
            raise _Bail('shell:grouping')
        elif c in '{}' and not b.in_word and (i + 1 >= n or cmd[i + 1] in ' \t\r\n;'):
            raise _Bail('shell:grouping')
        else:
            b.add(c)
            i += 1
    return b.done()


def _lex_powershell(cmd: str) -> _Segments:
    """The same split for PowerShell: backtick escapes, `''` inside single
    quotes. Script blocks, sub-expressions, parentheses, here-strings and the
    call operator are not looked into."""
    b = _Builder()
    i, n = 0, len(cmd)
    while i < n:
        c = cmd[i]
        nxt = cmd[i + 1:i + 2]
        if c == '`':
            if nxt and nxt != '\n':
                b.add(nxt)
            i += 2
        elif c == '@' and nxt in ('"', "'"):
            raise _Bail('shell:heredoc')
        elif c == "'":
            j = i + 1
            while True:
                k = cmd.find("'", j)
                if k < 0:
                    raise _Bail('shell:unbalanced-quote')
                b.add(cmd[j:k])
                if cmd[k + 1:k + 2] != "'":
                    break
                b.add("'")
                j = k + 2
            i = k + 1
        elif c == '"':
            j = i + 1
            start = j
            while j < n and cmd[j] != '"':
                d = cmd[j]
                if d == '$' and cmd[j + 1:j + 2] == '(':
                    raise _Bail('shell:substitution')
                if d == '`' and j + 1 < n:
                    b.add(cmd[start:j])
                    b.add(cmd[j + 1])
                    j += 2
                    start = j
                    continue
                j += 1
            if j >= n:
                raise _Bail('shell:unbalanced-quote')
            b.add(cmd[start:j])
            i = j + 1
        elif c in '(){}' or (c in '$@' and nxt in ('(', '{')):
            raise _Bail('shell:substitution' if c == '$' else 'shell:grouping')
        elif c == '<':
            raise _Bail('shell:redirect')
        elif c == '>':
            b.fd_prefix(also='*')
            i = _redirect(cmd, i + 1)
        elif c == '&':
            if nxt != '&':
                raise _Bail('shell:call-operator')
            b.op('&&')
            i += 2
        elif c == '|':
            b.op('||' if nxt == '|' else '|')
            i += 2 if nxt == '|' else 1
        elif c in ';\n':
            b.op(';')
            i += 1
        elif c in ' \t\r':
            b.end_word()
            i += 1
        elif c == '#' and not b.in_word:
            j = cmd.find('\n', i)
            i = n if j < 0 else j
        else:
            b.add(c)
            i += 1
    return b.done()


# ── shell: what one simple command is ───────────────────────────────────────

class _Ctx:
    """What a segment needs to know about the command around it."""

    def __init__(self, dialect: str, memory_dirs: Sequence[str]) -> None:
        self.dialect = dialect
        self.memory_dirs = memory_dirs
        self.cwd = ''          # set by a `cd` earlier in the same command
        self.piped = False     # this segment reads the one before it

    def resolve(self, path: str) -> str:
        p = _norm(path)
        if not self.cwd or p.startswith(('/', '~', '$')) or re.match(r'^[A-Za-z]:', p):
            return p
        return self.cwd.rstrip('/') + '/' + p

    def operands(self, paths: Sequence[str],
                 answers: FrozenSet[int] = frozenset()) -> Verdict:
        """The kind of what a reader prints, with the path rule that decided it."""
        v = _combine([_operand_kind(self.resolve(p), self.memory_dirs) for p in paths])
        return Verdict(v.kind, v.rule, answers)

    def listing(self, paths: Sequence[str], rule: str,
                answers: FrozenSet[int] = frozenset()) -> Verdict:
        """A listing of names. A listing of the memory directory is memory."""
        if any(is_memory_path(self.resolve(p), self.memory_dirs) for p in paths):
            return Verdict('memory', 'fs:memory-listing', answers)
        return Verdict('file-state', rule, answers)


_ONE = frozenset({1})
_ASSIGN = re.compile(r'^[A-Za-z_]\w*=')
# PATH decides which program a bare name runs; a proxy variable decides who
# answers a localhost URL. With either set, the command text no longer says
# what was observed.
_ASSIGN_VOIDS = re.compile(r'^(?:PATH|(?:HTTPS?|ALL)_PROXY)=', re.I)
_DURATION = re.compile(r'^\d+(?:\.\d+)?[smhd]?$')
_PLAIN_NAME = re.compile(r'^[\w.+-]+$')


def _prog(word: str) -> str:
    base = word.replace('\\', '/').rsplit('/', 1)[-1].lower()
    for tail in ('.exe', '.cmd', '.bat'):
        if base.endswith(tail):
            return base[:-len(tail)]
    return base


class _Reader(NamedTuple):
    """How to find the FILE operands of a program that prints file content."""
    value_opts: FrozenSet[str] = frozenset()   # the next word is the option's value
    lead: int = 0                              # leading operands that are not files
    lead_opts: FrozenSet[str] = frozenset()    # options that supply the lead instead
    write_opts: FrozenSet[str] = frozenset()   # options that make it write or run
    tree_opts: FrozenSet[str] = frozenset()    # with these, no path means the cwd
    always_tree: bool = False                  # no path and nothing piped in: the cwd
    answers: FrozenSet[int] = frozenset()


def _fs(*names: str) -> FrozenSet[str]:
    return frozenset(names)


_GREP = _Reader(
    value_opts=_fs('-e', '-f', '-m', '-A', '-B', '-C', '-d', '-D', '--include',
                   '--exclude', '--exclude-dir', '--max-count', '--context',
                   '--after-context', '--before-context', '--label', '--regexp',
                   '--file'),
    lead=1, lead_opts=_fs('-e', '-f', '--regexp', '--file'),
    tree_opts=_fs('-r', '-R', '--recursive', '--dereference-recursive'),
    answers=_ONE)

_READERS: Dict[str, _Reader] = {
    'cat': _Reader(), 'tac': _Reader(), 'less': _Reader(), 'more': _Reader(),
    'bat': _Reader(), 'rev': _Reader(), 'strings': _Reader(), 'wc': _Reader(),
    'nl': _Reader(value_opts=_fs('-b', '-n', '-w', '-s', '-v', '-i')),
    'head': _Reader(value_opts=_fs('-n', '-c', '--lines', '--bytes')),
    'tail': _Reader(value_opts=_fs('-n', '-c', '--lines', '--bytes')),
    'cut': _Reader(value_opts=_fs('-d', '-f', '-c', '-b', '--delimiter', '--fields',
                                  '--characters', '--bytes', '--output-delimiter')),
    'sort': _Reader(value_opts=_fs('-k', '-t', '-S', '-T', '--key', '--field-separator',
                                   '--parallel'),
                    write_opts=_fs('-o', '--output')),
    'fold': _Reader(value_opts=_fs('-w')),
    'column': _Reader(value_opts=_fs('-s', '-c', '-o')),
    'tr': _Reader(lead=99),
    'diff': _Reader(value_opts=_fs('-U', '-C', '-I', '-x', '--label', '--exclude'),
                    answers=_ONE),
    'cmp': _Reader(answers=_ONE),
    'grep': _GREP, 'egrep': _GREP, 'fgrep': _GREP,
    'rg': _Reader(
        value_opts=_fs('-e', '-f', '-m', '-A', '-B', '-C', '-g', '-t', '-T', '-j',
                       '-d', '-M', '-E', '--glob', '--iglob', '--type', '--type-not',
                       '--threads', '--max-depth', '--max-columns', '--max-count',
                       '--context', '--after-context', '--before-context', '--sort',
                       '--sortr', '--color', '--colors', '--encoding',
                       '--max-filesize', '--regexp', '--file'),
        lead=1, lead_opts=_fs('-e', '-f', '--regexp', '--file', '--files', '--type-list'),
        write_opts=_fs('--pre', '--pre-glob', '--hostname-bin'),
        always_tree=True, answers=_ONE),
}

# uniq's second operand is its OUTPUT file.
_UNIQ_VALUE = _fs('-f', '-s', '-w')


def _operands(args: Sequence[str], r: _Reader) -> Tuple[Optional[List[str]], bool]:
    """(file operands, tree) for a reader, or (None, False) when an option
    makes it write. `tree` is True under a recursive option."""
    lead = r.lead
    tree = False
    files: List[str] = []
    skip = False
    literal = False
    for a in args:
        if skip:
            skip = False
            continue
        if not literal and a.startswith('-') and len(a) > 1:
            if a == '--':
                literal = True
                continue
            key = a.split('=', 1)[0]
            if key in r.write_opts:
                return None, False
            if key in r.tree_opts:
                tree = True
            if key in r.lead_opts:
                lead = 0
            if a in r.value_opts:
                skip = True
            elif not a.startswith('--') and len(a) > 2 and a[1:].isalpha():
                # a cluster of short flags: -rn, -rne PATTERN
                last = '-' + a[-1]
                if any('-' + ch in r.write_opts for ch in a[1:]):
                    return None, False
                if any('-' + ch in r.tree_opts for ch in a[1:]):
                    tree = True
                if last in r.value_opts:
                    skip = True
                    if last in r.lead_opts:
                        lead = 0
            continue
        if lead > 0:
            lead -= 1
            continue
        files.append(a)
    return files, tree


def _read(prog: str, args: Sequence[str], ctx: _Ctx) -> Verdict:
    r = _READERS[prog]
    files, tree = _operands(args, r)
    if files is None:
        return _write('shell:writes-file')
    if not files:
        if tree or (r.always_tree and not ctx.piped):
            v = _tree_kind(ctx.cwd or '.', ctx.memory_dirs)
            return Verdict(v.kind, v.rule, r.answers)
        return Verdict(_NEUTRAL, 'filter', r.answers)
    return ctx.operands(files, r.answers)


# sed: only scripts that print or substitute. `w file` and `e` are the ways a
# sed script writes or runs; rather than hunt for them, a script is accepted
# only when every command in it has one of these shapes.
_SED_ADDR = r'(?:\d+|\$|/(?:[^/\\\n]|\\.)*/)'
_SED_SUB = '|'.join(
    r's{d}(?:[^{d}\\\n]|\\.)*{d}(?:[^{d}\\\n]|\\.)*{d}[gpiI0-9]*'.format(d=re.escape(d))
    for d in '/|#,@')
_SED_CMD = re.compile(
    r'\s*(?:' + _SED_ADDR + r'(?:\s*,\s*(?:' + _SED_ADDR + r'|\+\d+))?)?\s*!?\s*'
    r'(?:[pqdnN=l]|' + _SED_SUB + r')\s*')
_SED_VALUE = _fs('-e', '-f', '-l', '--expression', '--file', '--line-length')


def _sed(args: Sequence[str], ctx: _Ctx) -> Verdict:
    scripts: List[str] = []
    files: List[str] = []
    take = ''
    for a in args:
        if take:
            if take in ('-e', '--expression'):
                scripts.append(a)
            elif take in ('-f', '--file'):
                return _write('shell:sed-script-file')
            take = ''
        elif a.startswith('-') and len(a) > 1:
            key = a.split('=', 1)[0]
            if key.startswith('-i') or key == '--in-place' or (
                    not a.startswith('--') and 'i' in a[1:] and a[1:].isalpha()):
                return _write('shell:writes-file')
            if a in _SED_VALUE:
                take = a
            elif a.startswith('--expression='):
                scripts.append(a.split('=', 1)[1])
            elif not a.startswith('--') and a.endswith('e') and a[1:].isalpha():
                take = '-e'
        elif not scripts:
            scripts.append(a)
        else:
            files.append(a)
    for script in scripts:
        if len(script) > 2000:
            return _write('shell:sed-script')
        for piece in re.split(r'[;\n]', script):
            if piece.strip() and not _SED_CMD.fullmatch(piece):
                return _write('shell:sed-script')
    if not scripts:
        return _write('shell:sed-script')
    if not files:
        return Verdict(_NEUTRAL, 'filter')
    return ctx.operands(files)


_AWK_UNSAFE = re.compile(r'system|getline|close|[>|]')


def _awk(args: Sequence[str], ctx: _Ctx) -> Verdict:
    program = None
    files: List[str] = []
    skip = False
    for a in args:
        if skip:
            skip = False
        elif a.startswith('-') and len(a) > 1 and program is None:
            if a in ('-f', '--file') or a.startswith(('-f', '--file=', '-i', '--include',
                                                       '-l', '--load', '-E', '--exec')):
                return _write('shell:awk-script-file')
            skip = a in ('-F', '-v', '--field-separator', '--assign')
        elif program is None:
            program = a
        elif not _ASSIGN.match(a):
            files.append(a)
    if program is None or _AWK_UNSAFE.search(program):
        return _write('shell:awk-script')
    if not files:
        return Verdict(_NEUTRAL, 'filter')
    return ctx.operands(files)


_JQ_VALUES = {'--arg': 2, '--argjson': 2, '--slurpfile': 2, '--rawfile': 2,
              '--indent': 1, '-f': 1, '--from-file': 1, '-L': 1, '--seq': 0}


def _jq(args: Sequence[str], ctx: _Ctx) -> Verdict:
    files: List[str] = []
    lead = 1
    skip = 0
    for a in args:
        if skip:
            skip -= 1
        elif a.startswith('-') and len(a) > 1:
            skip = _JQ_VALUES.get(a, 0)
            if a in ('-f', '--from-file'):
                return _write('shell:jq-script-file')
        elif lead:
            lead -= 1
        else:
            files.append(a)
    if not files:
        return Verdict(_NEUTRAL, 'filter')
    return ctx.operands(files)


def _uniq(args: Sequence[str], ctx: _Ctx) -> Verdict:
    files, _ = _operands(args, _Reader(value_opts=_UNIQ_VALUE))
    if files is None or len(files) > 1:
        return _write('shell:writes-file')
    if not files:
        return Verdict(_NEUTRAL, 'filter')
    return ctx.operands(files)


_FINDSTR_OPT = re.compile(r'^/[A-Za-z]{1,2}(?::.*)?$')


def _findstr(args: Sequence[str], ctx: _Ctx) -> Verdict:
    lead = 1
    tree = False
    files: List[str] = []
    for a in args:
        if _FINDSTR_OPT.match(a):
            head = a[:3].lower()
            if head in ('/c:', '/g:'):
                lead = 0
            if a[:2].lower() == '/s':
                tree = True
        elif lead:
            lead -= 1
        else:
            files.append(a)
    if not files:
        if tree:
            v = _tree_kind(ctx.cwd or '.', ctx.memory_dirs)
            return Verdict(v.kind, v.rule, _ONE)
        return Verdict(_NEUTRAL, 'filter', _ONE)
    return ctx.operands(files, _ONE)


_FIND_ACTS = _fs('-delete', '-exec', '-execdir', '-ok', '-okdir', '-fprint',
                 '-fprintf', '-fprint0', '-fls')
_TEST_FILE_OPS = _fs('-e', '-f', '-d', '-s', '-L', '-h', '-r', '-w', '-x')


def _paths_only(args: Sequence[str]) -> List[str]:
    return [a for a in args if not a.startswith('-')]


def _find(args: Sequence[str], ctx: _Ctx) -> Verdict:
    if any(a in _FIND_ACTS for a in args):
        return _write('shell:find-action')
    roots: List[str] = []
    for a in args:
        if a.startswith('-') or a in ('!', '('):
            break
        roots.append(a)
    return ctx.listing(roots or ['.'], 'fs:listing')


def _test(args: Sequence[str], ctx: _Ctx) -> Verdict:
    paths = [args[i + 1] for i, a in enumerate(args[:-1]) if a in _TEST_FILE_OPS]
    if not paths:
        return Verdict(_NEUTRAL, 'test', _ONE)
    return ctx.listing(paths, 'fs:test', _ONE)


# git ------------------------------------------------------------------------

_GIT_GLOBAL_VALUE = _fs('-C', '--git-dir', '--work-tree', '--namespace')
_GIT_GLOBAL_FLAGS = _fs('--no-pager', '-P', '--paginate', '-p', '--no-replace-objects',
                        '--bare', '--literal-pathspecs', '--no-optional-locks',
                        '--glob-pathspecs', '--noglob-pathspecs', '--icase-pathspecs')
# `git -c alias.status=!cmd status` runs cmd. Only settings that change how
# output is printed are let through.
_GIT_SAFE_CONFIG = re.compile(
    r'^(?:core\.quotepath|core\.autocrlf|core\.safecrlf|color\.[\w.]+|advice\.[\w.]+'
    r'|log\.date|i18n\.\w+)=', re.I)
# Options that make a read verb write a file or run a program.
_GIT_DENY = ('--output', '--upload-pack', '--exec', '--ext-diff',
             '--open-files-in-pager', '--textconv')
_GIT_LIVE = _fs('status', 'rev-parse', 'rev-list', 'merge-base', 'ls-files', 'ls-tree',
                'ls-remote', 'describe', 'shortlog', 'name-rev', 'for-each-ref',
                'show-ref', 'count-objects', 'cherry', 'check-ignore', 'check-attr',
                'check-ref-format', 'var', 'version', 'verify-commit', 'verify-tag')
_GIT_LOGS = _fs('log', 'whatchanged', 'show-branch', 'reflog')
_GIT_PLUMBING_DIFF = _fs('diff-tree', 'diff-index', 'diff-files')
_GIT_PATCH = _fs('-p', '-u', '--patch', '--cc', '--full-diff')
_GIT_NO_PATCH = _fs('--stat', '--shortstat', '--numstat', '--name-only', '--name-status',
                    '--quiet', '--summary', '--dirstat', '--raw', '--check', '-s',
                    '--no-patch')
_GIT_FILE_AT_REV = re.compile(r'^[^:\s-][^:\s]*:(.+)$')

_BRANCH_WRITE = _fs('-d', '-D', '-m', '-M', '-c', '-C', '-u', '-f', '-t', '--delete',
                    '--move', '--copy', '--set-upstream-to', '--unset-upstream',
                    '--edit-description', '--force', '--track', '--no-track',
                    '--set-upstream', '--create-reflog', '--recurse-submodules')
_BRANCH_VALUE = _fs('--contains', '--no-contains', '--merged', '--no-merged',
                    '--points-at', '--sort', '--format', '--color', '--column',
                    '--abbrev')
_BRANCH_FLAGS = _fs('-a', '-r', '-v', '-vv', '-q', '-i', '--all', '--remotes',
                    '--verbose', '--show-current', '--no-color', '--no-column',
                    '--no-abbrev', '--ignore-case', '--omit-empty', '--quiet')
_TAG_WRITE = _fs('-a', '-s', '-u', '-f', '-d', '-m', '-F', '-e', '--annotate', '--sign',
                 '--local-user', '--force', '--delete', '--message', '--file', '--edit',
                 '--create-reflog', '--cleanup', '--no-sign')
_TAG_FLAGS = _fs('-v', '--verify', '-n', '-i', '--ignore-case', '--no-color',
                 '--no-column', '--omit-empty')

_CFG_FLAGS = _fs('--global', '--local', '--system', '--worktree', '--null', '-z',
                 '--name-only', '--show-origin', '--show-scope', '--bool', '--int',
                 '--bool-or-int', '--path', '--expiry-date', '--includes',
                 '--no-includes', '--no-type', '--fixed-value')
_CFG_VALUE = _fs('--file', '-f', '--blob', '--type', '--default')
_CFG_READ = _fs('--get', '--get-all', '--get-regexp', '--get-urlmatch', '--list', '-l',
                '--get-color', '--get-colorbool')


def _listing_verb(args: Sequence[str], write: FrozenSet[str], value: FrozenSet[str],
                  flags: FrozenSet[str], write_chars: str) -> bool:
    """`git branch` and `git tag` list or write by argument. True only when
    every argument is one the list form takes: a closed set, so a new or
    unknown option is a write."""
    listing = False
    names = 0
    skip = False
    for a in args:
        if skip:
            skip = False
            continue
        key = a.split('=', 1)[0]
        if not a.startswith('-'):
            names += 1
        elif a in write or key in write:
            return False
        elif a in ('-l', '--list'):
            listing = True
        elif key in value:
            skip = '=' not in a
        elif a in flags:
            if a in ('-v', '--verify') and flags is _TAG_FLAGS:
                listing = True   # `git tag -v NAME` verifies, it does not create
        elif a.startswith('--') or not a[1:].isalpha():
            if not (flags is _TAG_FLAGS and re.match(r'^-n\d*$', a)):
                return False
        else:   # a cluster of short flags: -av, -vv, -al
            if any(ch in write_chars for ch in a[1:]):
                return False
            if any('-' + ch not in flags and ch != 'l' for ch in a[1:]):
                return False
            listing = listing or 'l' in a[1:]
    return listing or names == 0


def _git_config(args: Sequence[str]) -> Verdict:
    rest: List[str] = []
    read = False
    skip = False
    for a in args:
        if skip:
            skip = False
            continue
        key = a.split('=', 1)[0]
        if a in _CFG_FLAGS:
            continue
        if key in _CFG_VALUE:
            skip = '=' not in a
        elif a in _CFG_READ:
            read = True
        elif a.startswith('-'):
            return _write('git:config-write')
        else:
            rest.append(a)
    if read or rest[:1] in (['get'], ['list']) or (
            len(rest) == 1 and rest[0] not in ('set', 'unset', 'edit', 'rename-section',
                                               'remove-section')):
        return Verdict('live', 'git:config-get', _ONE)
    return _write('git:config-write')


def _git_paths(args: Sequence[str], ctx: _Ctx, fallback: Verdict) -> Verdict:
    """For a git verb that prints file CONTENT: the kind of the files it
    names after `--`. A committed file is never this machine's state, so
    nothing here is stronger than `code`."""
    if '--' not in args:
        return fallback
    paths = list(args[args.index('--') + 1:])
    if not paths:
        return fallback
    v = ctx.operands(paths)
    return Verdict(v.kind if v.kind in ('memory', 'doc') else 'code', fallback.rule,
                   fallback.answers)


def _git(args: Sequence[str], ctx: _Ctx) -> Verdict:
    i = 0
    while i < len(args):
        a = args[i]
        if a in _GIT_GLOBAL_VALUE:
            i += 2
        elif a == '-c':
            if not _GIT_SAFE_CONFIG.match(args[i + 1] if i + 1 < len(args) else ''):
                return _write('git:config-override')
            i += 2
        elif a in _GIT_GLOBAL_FLAGS or a.startswith(('--git-dir=', '--work-tree=',
                                                       '--namespace=')):
            i += 1
        else:
            break
    if i >= len(args):
        return _write('git:no-verb')
    verb, rest = args[i], list(args[i + 1:])
    if verb in ('--version', 'version'):
        return Verdict('live', 'version')
    if any(a.startswith(_GIT_DENY) for a in rest):
        return _write('git:writes-or-runs')
    quiet = '--quiet' in rest or '-q' in rest

    if verb in _GIT_LIVE:
        answers: FrozenSet[int] = frozenset()
        if verb == 'merge-base' and '--is-ancestor' in rest:
            answers = _ONE
        elif verb in ('rev-parse', 'show-ref') and ('--verify' in rest or quiet):
            answers = _ONE
        elif verb == 'ls-remote' and '--exit-code' in rest:
            answers = frozenset({2})
        elif verb == 'check-ignore':
            answers = _ONE
        return Verdict('live', 'git:' + verb, answers)
    if verb in _GIT_LOGS:
        if verb == 'reflog' and rest[:1] in (['expire'], ['delete']):
            return _write('git:reflog-write')
        if any(a in _GIT_PATCH or a.startswith('-L') for a in rest):
            return _git_paths(rest, ctx, Verdict('code', 'git:patch'))
        return Verdict('live', 'git:' + verb)
    if verb == 'diff' or verb in _GIT_PLUMBING_DIFF:
        answers = _ONE if (quiet or '--exit-code' in rest) else frozenset()
        summary = any(a.split('=', 1)[0] in _GIT_NO_PATCH for a in rest)
        patch = any(a in _GIT_PATCH for a in rest)
        if patch or not (summary or verb in _GIT_PLUMBING_DIFF):
            return _git_paths(rest, ctx, Verdict('code', 'git:patch', answers))
        return Verdict('live', 'git:' + verb, answers)
    if verb in ('show', 'cat-file'):
        named = [m.group(1) for m in (_GIT_FILE_AT_REV.match(a) for a in rest) if m]
        if named:
            v = ctx.operands(named)
            return Verdict(v.kind if v.kind in ('memory', 'doc') else 'code',
                           'git:file-at-rev')
        if verb == 'cat-file':
            if any(a in ('-e', '-t', '-s') for a in rest):
                return Verdict('live', 'git:cat-file', _ONE)
            return Verdict('code', 'git:object')
        if any(a.split('=', 1)[0] in _GIT_NO_PATCH for a in rest):
            return Verdict('live', 'git:show')
        return _git_paths(rest, ctx, Verdict('code', 'git:patch'))
    if verb == 'grep':
        if any(a == '-O' or a.startswith('-O') for a in rest):
            return _write('git:writes-or-runs')
        return _git_paths(rest, ctx, Verdict('code', 'search:git-grep', _ONE))
    if verb in ('blame', 'annotate', 'range-diff'):
        return Verdict('code', 'git:patch')
    if verb == 'branch':
        if _listing_verb(rest, _BRANCH_WRITE, _BRANCH_VALUE, _BRANCH_FLAGS, 'dDmMcCuft'):
            return Verdict('live', 'git:branch')
        return _write('git:branch-write')
    if verb == 'tag':
        if _listing_verb(rest, _TAG_WRITE, _BRANCH_VALUE, _TAG_FLAGS, 'asufdmFe'):
            return Verdict('live', 'git:tag')
        return _write('git:tag-write')
    if verb == 'remote':
        if all(a in ('-v', '--verbose') for a in rest) or rest[:1] in (['show'], ['get-url']):
            return Verdict('live', 'git:remote')
        return _write('git:remote-write')
    if verb == 'config':
        return _git_config(rest)
    if verb == 'stash':
        if rest[:1] == ['list']:
            return Verdict('live', 'git:stash-list')
        if rest[:1] == ['show']:
            if any(a in _GIT_PATCH for a in rest):
                return Verdict('code', 'git:patch')
            return Verdict('live', 'git:stash-show')
        return _write('git:stash-write')
    if verb == 'worktree':
        return Verdict('live', 'git:worktree-list') if rest[:1] == ['list'] else _write(
            'git:worktree-write')
    if verb == 'submodule':
        if not rest or rest[0] in ('status', 'summary'):
            return Verdict('live', 'git:submodule-status')
        return _write('git:submodule-write')
    if verb == 'symbolic-ref':
        names = _paths_only(rest)
        if len(names) == 1 and not any(a in ('-d', '--delete', '-m') for a in rest):
            return Verdict('live', 'git:symbolic-ref', _ONE)
        return _write('git:symbolic-ref-write')
    return _write('git:write-verb')


# gh -------------------------------------------------------------------------

_GH_READ: Dict[str, FrozenSet[str]] = {
    'pr': _fs('view', 'list', 'status', 'checks', 'diff'),
    'issue': _fs('view', 'list', 'status'),
    'repo': _fs('view', 'list'),
    'run': _fs('view', 'list'),
    'release': _fs('view', 'list'),
    'workflow': _fs('view', 'list'),
    'auth': _fs('status'),
    'label': _fs('list'),
    'cache': _fs('list'),
    'secret': _fs('list'),
    'variable': _fs('list', 'get'),
    'ruleset': _fs('list', 'view', 'check'),
    'gist': _fs('view', 'list'),
}
_GH_API_VALUE = _fs('--jq', '-q', '-H', '--header', '--template', '-t', '--hostname',
                    '--cache', '--preview', '-p')
_GH_API_FLAGS = _fs('--paginate', '--slurp', '--include', '-i', '--silent', '--verbose')
_GH_API_FIELDS = _fs('-f', '-F', '--field', '--raw-field')


def _gh_api(args: Sequence[str]) -> Verdict:
    """`gh api` is GET only while nothing sets a method or a field: one field
    turns the default method into POST."""
    method = ''
    fields = False
    skip = False
    for a in args:
        if skip == 'method':
            method, skip = a, False
        elif skip:
            skip = False
        elif a in ('-X', '--method'):
            skip = 'method'
        elif a.startswith('--method='):
            method = a.split('=', 1)[1]
        elif a.startswith('-X') and len(a) > 2:
            method = a[2:]
        elif a in _GH_API_FIELDS:
            fields, skip = True, True
        elif a.startswith(('-f', '-F', '--field=', '--raw-field=')):
            fields = True
        elif a in _GH_API_VALUE:
            skip = True
        elif a in _GH_API_FLAGS or a.startswith(('--jq=', '--template=', '--hostname=',
                                                  '--cache=')):
            continue
        elif a.startswith('-'):
            return _write('gh:api-option')   # --input and anything unknown
    if method.upper() == 'GET' or (not method and not fields):
        return Verdict('live', 'gh:api-get')
    return _write('gh:api-write')


def _gh(args: Sequence[str]) -> Verdict:
    words: List[str] = []
    skip = False
    for a in args:
        if skip:
            skip = False
        elif a in ('-R', '--repo'):
            skip = True
        elif not a.startswith('-'):
            words.append(a)
    if not words:
        return _write('gh:no-verb')
    if words[0] == 'api':
        return _gh_api(args[args.index('api') + 1:])
    if any(a in ('--web', '-w') for a in args):
        return _write('gh:opens-browser')
    if words[0] in ('status', 'version'):
        return Verdict('live', 'gh:' + words[0])
    if words[0] == 'search' and len(words) > 1:
        return Verdict('live', 'gh:search')
    if words[:2] == ['pr', 'diff']:
        return Verdict('code', 'git:patch')   # file content, as `git diff` is
    if len(words) > 1 and words[1] in _GH_READ.get(words[0], frozenset()):
        return Verdict('live', 'gh:%s-%s' % (words[0], words[1]))
    return _write('gh:write-verb')


# http -----------------------------------------------------------------------

_URL = re.compile(
    r'^(?:(?P<scheme>[a-z][a-z0-9+.-]*)://)?(?P<host>\[[0-9a-f:]+\]|[^/:?#\s@]+)'
    r'(?::(?P<port>\d{1,5}))?(?P<path>[/?#].*)?$', re.I)
_LOCAL_HOSTS = frozenset({'localhost', '[::1]', '0.0.0.0'})
_DOMAIN = re.compile(r'^[a-z0-9-]+(?:\.[a-z0-9-]+)+$', re.I)
# The local routes whose answer is the server's own state, and nothing an
# agent or a person wrote. Closed, and matched on the WHOLE route: each
# handler was read before its route was listed, and a route nobody read is not
# here. Left out on purpose, because the answer carries written text:
# /api/processes (command_preview is the task text), /api/system/restart/status
# (task_preview, hivemind title), /api/projects (activity log, next backlog
# item), /api/schedules (task text), /api/floor and every agent/... route (task
# text, log lines, job output). The root `/` is out too: it is a page, and this
# module cannot tell Clayrune's port from a dev server's.
LOCAL_LIVE_ROUTES = frozenset({
    '/api/config',                  # the editable settings and their values
    '/api/version',                 # deploy hash of the served assets
    '/api/system/heartbeat',        # started_at, pid, uptime
    '/api/system/status',           # cached model, CLI version, rate limit, alarms
    '/api/system/update/status',    # commit, branch, commits behind
    '/api/engine/preferences',      # providers, defaults, allowance
    '/api/agent/providers',         # runtimes installed, versions, sign-in state
    '/api/browser/profiles',        # profile names, sizes, which is in use
})
# Routes that hand back what a third-party page shows.
_LOCAL_PAGE_ROUTES = frozenset({
    '/api/browser/read', '/api/browser/read-digest', '/api/browser/agent-read',
    '/api/browser/elements', '/api/browser/screenshot'})
# Local routes by path segment. These hand back text somebody wrote earlier
# (a chat, a plan, a backlog item, a served file), not the state of anything.
_LOCAL_DOC_SEGMENTS = frozenset({
    'backlog', 'docs', 'documents', 'document-file', 'journal', 'changelog',
    'conversation', 'conversations', 'conversation-pages', 'transcript',
    'search-chats', 'search', 'plan', 'plans', 'plan-file', 'rules', 'skills',
    'log', 'history', 'chat', 'report', 'digest', 'proposed-artifact',
    'feedback', 'notes', 'note', 'positions'})
_LOCAL_FILE_SEGMENTS = frozenset({'serve-file', 'serve-image', 'static', 'uploads',
                                  'media'})
_BROWSER_READ = re.compile(r'/api/browser/read(?:-digest)?(?:[/?#]|$)')


def url_kind(url: str) -> Optional[Verdict]:
    """The kind of a GET of `url`, or None when the target cannot be read off
    the text (a variable, a file:// URL). A GET of the local server is live
    only for a route on `LOCAL_LIVE_ROUTES`; any other local route is a doc,
    a memory read, or a third-party page."""
    u = url.strip().strip('"\'')
    m = _URL.match(u)
    if not m:
        return None
    scheme = (m.group('scheme') or '').lower()
    host = m.group('host').lower()
    exact = re.split(r'[?#]', m.group('path') or '/', maxsplit=1)[0]
    route = exact.lower()
    # A variable in the host or the route: which route it is cannot be read.
    if any(c in host + route for c in '$%{`'):
        return None
    if scheme and scheme not in ('http', 'https'):
        return None
    local = host in _LOCAL_HOSTS or re.match(r'^127(?:\.\d{1,3}){3}$', host) is not None
    if not local:
        if not _DOMAIN.match(host) or not (scheme or m.group('path') or m.group('port')):
            return None
        return Verdict('external', 'http:external')
    segments = frozenset(route.split('/'))
    if 'memory' in segments:
        return Verdict('memory', 'http:local-memory')
    # The whole route as typed: no prefix, no trailing slash, no other case.
    # Anything else is a different route, or a 404 page that exits 0.
    if exact in LOCAL_LIVE_ROUTES:
        return Verdict('live', 'http:local')
    if route in _LOCAL_PAGE_ROUTES:
        return Verdict('external', 'http:browser-page')
    if segments & _LOCAL_DOC_SEGMENTS:
        return Verdict('doc', 'http:local-doc')
    if segments & _LOCAL_FILE_SEGMENTS:
        # the file served may be a doc or a memory file: nothing stronger
        return Verdict('doc', 'http:local-file')
    # A route nobody read the handler of. It may relay task text, log lines or
    # command output, so it is never a check.
    return Verdict('doc', 'http:local-other')


_CURL_SHORT_FLAGS = frozenset('sSfLkviIGNqg46#0')
_CURL_SHORT_VALUE = {'H': 'ok', 'w': 'ok', 'm': 'ok', 'A': 'ok', 'e': 'ok', 'x': 'route',
                     'u': 'ok', 'b': 'ok', 'r': 'ok', 'X': 'method', 'd': 'body',
                     'F': 'body', 'T': 'body', 'o': 'out'}
_CURL_LONG_FLAGS = _fs(
    '--silent', '--show-error', '--fail', '--fail-with-body', '--location',
    '--insecure', '--verbose', '--include', '--head', '--get', '--compressed',
    '--no-buffer', '--globoff', '--http1.0', '--http1.1', '--http2', '--ipv4',
    '--ipv6', '--no-progress-meter', '--location-trusted', '--tcp-nodelay',
    '--no-keepalive', '--path-as-is', '--disable', '--ssl-no-revoke',
    '--progress-bar')
_CURL_LONG_VALUE = {
    '--header': 'ok', '--write-out': 'ok', '--max-time': 'ok', '--connect-timeout': 'ok',
    '--user-agent': 'ok', '--referer': 'ok', '--proxy': 'route', '--user': 'ok',
    '--cookie': 'ok', '--range': 'ok', '--retry': 'ok', '--retry-delay': 'ok',
    '--retry-max-time': 'ok', '--resolve': 'route', '--noproxy': 'ok', '--cacert': 'ok',
    '--max-redirs': 'ok', '--oauth2-bearer': 'ok', '--url': 'url',
    '--request': 'method', '--output': 'out', '--data': 'body', '--data-raw': 'body',
    '--data-binary': 'body', '--data-urlencode': 'body', '--data-ascii': 'body',
    '--json': 'body', '--form': 'body', '--form-string': 'body', '--upload-file': 'body'}


def _curl(args: Sequence[str]) -> Verdict:
    """GET or HEAD only, nothing written to disk, straight to the host the URL
    names. Every option is on a closed list; one this module does not know
    makes the call a self-write."""
    method = ''
    body = get = False
    urls: List[str] = []
    take = ''

    def value(role: str, val: str) -> Optional[str]:
        nonlocal method, body
        if role == 'method':
            method = val
        elif role == 'body':
            body = True
        elif role == 'url':
            urls.append(val)
        elif role == 'out' and val.lower() not in _NULL_SINKS:
            return 'http:writes-file'
        elif role == 'route':
            # -x, --proxy, --resolve: the URL no longer says who answers
            return 'http:rerouted'
        return None

    for a in args:
        if take:
            bad = value(take, a)
            take = ''
            if bad:
                return _write(bad)
        elif a.startswith('--'):
            if a in _CURL_LONG_FLAGS:
                get = get or a == '--get'
            elif a in _CURL_LONG_VALUE:
                take = _CURL_LONG_VALUE[a]
            else:
                return _write('http:option')
        elif a.startswith('-') and len(a) > 1:
            for pos, ch in enumerate(a[1:], 1):
                if ch in _CURL_SHORT_FLAGS:
                    get = get or ch == 'G'
                elif ch in _CURL_SHORT_VALUE:
                    joined = a[pos + 1:]
                    if joined:
                        bad = value(_CURL_SHORT_VALUE[ch], joined)
                        if bad:
                            return _write(bad)
                    else:
                        take = _CURL_SHORT_VALUE[ch]
                    break
                else:
                    return _write('http:option')
        else:
            urls.append(a)
    if take or not urls:
        return _write('http:no-url')
    verb = method.upper()
    if verb == 'POST' and len(urls) == 1:
        v = url_kind(urls[0])
        if v and v.rule == 'http:browser-page' and _BROWSER_READ.search(urls[0].lower()):
            return Verdict('external', 'http:browser-read')
    if verb not in ('', 'GET', 'HEAD'):
        return _write('http:method')
    if body and not get:
        return _write('http:body')
    found = [url_kind(u) for u in urls]
    if any(v is None for v in found):
        return _write('http:url')
    return _combine([v for v in found if v is not None])


# simple programs ------------------------------------------------------------

_NEUTRALS = _fs('cd', 'pushd', 'popd', 'echo', 'printf', 'true', 'false', ':', 'sleep',
                'wait', 'set', 'export', 'unset', 'pwd', 'exit', 'clear', 'shopt')
_HOST_INFO = _fs('whoami', 'uname', 'uptime', 'id', 'nproc', 'free', 'ver', 'printenv',
                 'systeminfo', 'sw_vers', 'lsb_release', 'arch', 'locale', 'ipconfig',
                 'nvidia-smi')
_PROC_LIST = _fs('ps', 'tasklist', 'netstat', 'ss')
_FS_LIST = {'ls': frozenset({1, 2}), 'dir': frozenset({1, 2}), 'tree': frozenset(),
            'stat': _ONE, 'du': frozenset(), 'df': frozenset(), 'file': frozenset(),
            'realpath': _ONE, 'readlink': _ONE, 'which': _ONE, 'where': _ONE,
            'whereis': frozenset(), 'type': _ONE, 'md5sum': frozenset(),
            'sha1sum': frozenset(), 'sha256sum': frozenset(), 'cksum': frozenset()}
_PKG_READ: Dict[str, FrozenSet[str]] = {
    'pip': _fs('list', 'show', 'freeze', 'check'),
    'pip3': _fs('list', 'show', 'freeze', 'check'),
    'npm': _fs('ls', 'list', 'outdated', 'view', 'info', 'root', 'prefix'),
    'pnpm': _fs('ls', 'list', 'outdated'),
    'yarn': _fs('list', 'info', 'outdated'),
    'pipx': _fs('list'), 'winget': _fs('list'), 'brew': _fs('list', 'info'),
    'gem': _fs('list'), 'apt': _fs('list'),
}
_SVC_READ: Dict[str, FrozenSet[str]] = {
    'systemctl': _fs('status', 'is-active', 'is-enabled', 'is-failed', 'list-units',
                     'list-unit-files', 'list-timers', 'show', 'cat'),
    'launchctl': _fs('list', 'print', 'blame'),
    'docker': _fs('ps', 'images', 'version', 'info', 'inspect', 'port', 'top'),
    'sc': _fs('query', 'queryex', 'qc', 'qdescription'),
    'adb': _fs('devices'),
}
# Short spellings of "print your version". `--version` alone works for any
# program named without a path.
_VERSION_FORMS: Dict[str, FrozenSet[str]] = {
    'python': _fs('-V', '-VV'), 'python3': _fs('-V', '-VV'), 'py': _fs('-V', '-VV'),
    'node': _fs('-v'), 'npm': _fs('-v'), 'npx': _fs('-v'), 'pnpm': _fs('-v'),
    'yarn': _fs('-v'), 'bun': _fs('-v'), 'deno': _fs('-V'), 'go': _fs('version'),
    'docker': _fs('version', '-v'), 'java': _fs('-version'), 'rustc': _fs('-V'),
    'cargo': _fs('-V'), 'pip': _fs('-V'), 'pip3': _fs('-V'), 'gh': _fs('version'),
    'uv': _fs('-V'), 'codex': _fs('-V'), 'claude': _fs('-v'), 'ruby': _fs('-v'),
    'curl': _fs('-V'), 'pyright': frozenset(), 'git': frozenset(),
    'dotnet': _fs('--info', '--list-sdks', '--list-runtimes'),
}
_SCHTASKS_WRITE = _fs('/create', '/delete', '/change', '/run', '/end')
_PYTHONS = _fs('python', 'python3', 'py')

# `curl ... | python -c "import json,sys; print(json.load(sys.stdin)['x'])"` is
# how most probes of the local server are read. The one-liner is a filter only
# when all of this holds; anything else leaves the call a self-write.
_PY_MAX_CODE = 8000
_PY_PURE_MODULES = _fs('json', 'sys', 're', 'collections', 'datetime', 'itertools',
                       'math', 'textwrap', 'pprint', 'operator', 'functools',
                       'statistics', 'string', 'time', 'html', 'urllib.parse', 'base64',
                       'hashlib', 'unicodedata', 'decimal', 'fractions')
_PY_DENY_NAMES = _fs('open', 'exec', 'eval', 'compile', 'input', 'getattr', 'setattr',
                     'delattr', 'globals', 'locals', 'vars', 'breakpoint', 'help')
# Attributes that reach a file, a process or another module from a pure one
# (`json.codecs.open`, `sys.modules`).
_PY_DENY_ATTRS = _fs('open', 'modules', 'meta_path', 'path_hooks', 'system', 'popen',
                     'Popen', 'os', 'subprocess', 'shutil', 'pathlib', 'io', 'codecs',
                     'builtins', 'importlib', 'socket', 'tempfile', 'glob', 'fileinput',
                     'ctypes', 'pickle', 'shelve', 'sqlite3', 'webbrowser', 'f_globals',
                     'f_locals', 'f_builtins', 'gi_frame', 'tb_frame', 'settrace',
                     'setprofile')


def py_stdin_filter(code: str) -> bool:
    """True when a `python -c` one-liner only reads stdin and prints.

    Decided from its syntax tree, never by running it: every import is a
    module that touches nothing (`json`, `sys`, `re`, ...), no name or
    attribute reaches a file, a process or the interpreter's internals, and
    it reads `stdin`. This guards against the honest one-liner that also
    opens a file; it is not a sandbox, and nothing is ever executed."""
    if not isinstance(code, str) or len(code) > _PY_MAX_CODE or 'stdin' not in code:
        return False
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')    # a bad escape in the one-liner
            tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError, MemoryError, OverflowError):
        return False
    reads_stdin = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name not in _PY_PURE_MODULES for alias in node.names):
                return False
        elif isinstance(node, ast.ImportFrom):
            if node.level or node.module not in _PY_PURE_MODULES:
                return False
            if any(alias.name.startswith('_') or alias.name in _PY_DENY_ATTRS
                   for alias in node.names):
                return False
            reads_stdin = reads_stdin or (
                node.module == 'sys' and any(a.name == 'stdin' for a in node.names))
        elif isinstance(node, ast.Name):
            if node.id in _PY_DENY_NAMES or node.id.startswith('__'):
                return False
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith('_') or node.attr in _PY_DENY_ATTRS:
                return False
            reads_stdin = reads_stdin or node.attr == 'stdin'
    return reads_stdin


def _python(args: Sequence[str], ctx: _Ctx, depth: int) -> Verdict:
    if args[:2] == ['-m', 'pip'] and args[2:3] and args[2] in _PKG_READ['pip']:
        return Verdict('live', 'pkg:list')
    if args == ['-m', 'json.tool'] and ctx.piped:
        return Verdict(_NEUTRAL, 'filter')
    if len(args) == 2 and args[0] == '-c' and ctx.piped and py_stdin_filter(args[1]):
        return Verdict(_NEUTRAL, 'filter:python')
    script = _norm(args[0]).lower() if args and not args[0].startswith('-') else ''
    if script.rsplit('/', 1)[-1] == 'with-secret.py' and '--' in args:
        # this repo's credential wrapper: what runs is the command after `--`
        return _segment(list(args[args.index('--') + 1:]), ctx, depth + 1)
    if script.endswith('mail-mcp/read_digest.py'):
        return Verdict('external', 'mail-digest')
    return _write('shell:unknown-command')


def _program(prog: str, word: str, args: List[str], ctx: _Ctx, depth: int) -> Verdict:
    """One simple command on the shared (POSIX and native) table."""
    known_path = '/' not in word.replace('\\', '/') or prog in _VERSION_FORMS
    if known_path and _PLAIN_NAME.match(prog) and (
            args == ['--version'] or (len(args) == 1 and args[0] in
                                      _VERSION_FORMS.get(prog, frozenset()))):
        return Verdict('live', 'version')
    if prog in _NEUTRALS:
        if prog in ('cd', 'pushd') and args:
            ctx.cwd = ctx.resolve(args[-1])
        return Verdict(_NEUTRAL, prog)
    if prog in _READERS:
        return _read(prog, args, ctx)
    if prog == 'git':
        return _git(args, ctx)
    if prog == 'gh':
        return _gh(args)
    if prog == 'curl':
        return _curl(args)
    if prog in _PYTHONS:
        return _python(args, ctx, depth)
    if prog == 'sed':
        return _sed(args, ctx)
    if prog in ('awk', 'gawk'):
        return _awk(args, ctx)
    if prog == 'jq':
        return _jq(args, ctx)
    if prog == 'uniq':
        return _uniq(args, ctx)
    if prog == 'findstr':
        return _findstr(args, ctx)
    if prog == 'find':
        return _find(args, ctx)
    if prog in ('test', '[', '[['):
        return _test(args, ctx)
    if prog in _FS_LIST:
        return ctx.listing(_paths_only(args), 'fs:listing', _FS_LIST[prog])
    if prog in _HOST_INFO:
        return Verdict('live', 'host:info')
    if prog in _PROC_LIST:
        return Verdict('live', 'proc:listing')
    if prog in ('pgrep', 'lsof'):
        return Verdict('live', 'proc:listing', _ONE)
    if prog == 'date':
        if any(a in ('-s', '--set') or a.startswith('--set=') for a in args):
            return _write('shell:sets-clock')
        return Verdict('live', 'host:info')
    if prog == 'hostname':
        return Verdict('live', 'host:info') if not _paths_only(args) else _write(
            'shell:sets-hostname')
    if prog == 'ifconfig':
        return Verdict('live', 'host:info') if len(args) <= 1 else _write(
            'shell:unknown-command')
    if prog == 'schtasks':
        low = [a.lower() for a in args]
        if '/query' in low and not any(a in _SCHTASKS_WRITE for a in low):
            return Verdict('live', 'svc:status')
        return _write('shell:unknown-command')
    if prog in _SVC_READ:
        verbs = _paths_only(args)
        if verbs and verbs[0] in _SVC_READ[prog]:
            return Verdict('live', 'svc:status')
        return _write('shell:unknown-command')
    if prog in _PKG_READ:
        verbs = _paths_only(args)
        if verbs and verbs[0] in _PKG_READ[prog]:
            return Verdict('live', 'pkg:list')
        return _write('shell:unknown-command')
    if prog == 'uv' and args[:1] == ['pip'] and args[1:2] and args[1] in _PKG_READ['pip']:
        return Verdict('live', 'pkg:list')
    if prog == 'dpkg' and args[:1] and args[0] in ('-l', '-s', '--list', '--status'):
        return Verdict('live', 'pkg:list')
    if prog == 'xcrun' and args[:2] == ['simctl', 'list']:
        return Verdict('live', 'svc:status')
    return _write('shell:unknown-command')


# PowerShell -----------------------------------------------------------------

_PS_ALIASES = {
    'cd': 'set-location', 'sl': 'set-location', 'chdir': 'set-location',
    'sleep': 'start-sleep', 'echo': 'write-output', 'write': 'write-output',
    'select': 'select-object', 'sort': 'sort-object', 'measure': 'measure-object',
    'ft': 'format-table', 'fl': 'format-list', 'fw': 'format-wide',
    'group': 'group-object', 'gu': 'get-unique', 'gm': 'get-member',
    'where': 'where-object', '?': 'where-object', 'sls': 'select-string',
    'gc': 'get-content', 'cat': 'get-content', 'type': 'get-content',
    'gci': 'get-childitem', 'ls': 'get-childitem', 'dir': 'get-childitem',
    'gi': 'get-item', 'gp': 'get-itemproperty', 'gpv': 'get-itempropertyvalue',
    'rvpa': 'resolve-path', 'gcm': 'get-command', 'pwd': 'get-location',
    'gl': 'get-location', 'gps': 'get-process', 'ps': 'get-process',
    'gsv': 'get-service', 'gcim': 'get-ciminstance', 'gwmi': 'get-wmiobject',
    'iwr': 'invoke-webrequest', 'wget': 'invoke-webrequest',
    'irm': 'invoke-restmethod', 'date': 'get-date',
}
_PS_NEUTRAL = _fs(
    'set-location', 'push-location', 'pop-location', 'start-sleep', 'write-output',
    'write-host', 'out-null', 'out-host', 'out-string', 'select-object', 'sort-object',
    'measure-object', 'format-table', 'format-list', 'format-wide', 'convertto-json',
    'convertfrom-json', 'convertto-csv', 'convertfrom-csv', 'group-object',
    'get-unique', 'get-member', 'where-object', 'get-location')
_PS_LIVE = {
    'get-process': 'proc:listing', 'get-service': 'svc:status',
    'get-nettcpconnection': 'proc:listing', 'get-netudpendpoint': 'proc:listing',
    'get-ciminstance': 'proc:listing', 'get-wmiobject': 'proc:listing',
    'get-scheduledtask': 'svc:status', 'get-scheduledtaskinfo': 'svc:status',
    'get-job': 'proc:listing', 'get-date': 'host:info', 'get-uptime': 'host:info',
    'get-computerinfo': 'host:info', 'get-host': 'host:info',
    'get-culture': 'host:info', 'get-timezone': 'host:info',
    'get-netipaddress': 'host:info', 'get-netadapter': 'host:info',
    'get-volume': 'host:info', 'get-disk': 'host:info',
    'get-executionpolicy': 'host:info', 'get-hotfix': 'pkg:list',
    'get-package': 'pkg:list', 'get-module': 'pkg:list',
    'get-installedmodule': 'pkg:list', 'get-appxpackage': 'pkg:list',
}
_PS_LISTING = _fs('test-path', 'get-childitem', 'get-item', 'get-itemproperty',
                  'get-itempropertyvalue', 'resolve-path', 'get-filehash',
                  'get-command', 'get-acl')
# Names PowerShell resolves to something other than the POSIX tool.
_PS_NOT_SHARED = _fs('find', 'diff', 'tee', 'kill', 'rm', 'cp', 'mv', 'curl')
_PS_COMMON_VALUE = _fs('erroraction', 'ea', 'warningaction', 'wa', 'informationaction',
                       'outvariable', 'ov', 'pipelinevariable', 'pv', 'outbuffer', 'ob',
                       'errorvariable', 'ev')
_PS_COMMON_SWITCH = _fs('verbose', 'debug')
_PS_GC_VALUE = _fs('path', 'literalpath', 'totalcount', 'tail', 'first', 'head', 'last',
                   'encoding', 'delimiter', 'readcount', 'filter', 'include', 'exclude',
                   'stream', 'credential')
_PS_GC_SWITCH = _fs('raw', 'wait', 'force', 'asbytestream')
_PS_SLS_VALUE = _fs('pattern', 'path', 'literalpath', 'context', 'encoding', 'include',
                    'exclude', 'culture')
_PS_SLS_SWITCH = _fs('simplematch', 'casesensitive', 'quiet', 'list', 'allmatches',
                     'notmatch', 'raw', 'noemphasis')
_PS_WEB_VALUE = _fs('uri', 'method', 'headers', 'body', 'infile', 'outfile',
                    'contenttype', 'timeoutsec', 'maximumredirection', 'useragent',
                    'credential', 'websession', 'sessionvariable', 'proxy', 'form',
                    'custommethod', 'certificate', 'authentication', 'token',
                    'transferencoding', 'maximumretrycount', 'retryintervalsec',
                    'httpversion')
_PS_WEB_SWITCH = _fs('usebasicparsing', 'skipcertificatecheck', 'passthru',
                     'disablekeepalive', 'usedefaultcredentials',
                     'skipheadervalidation', 'allowunencryptedauthentication',
                     'noproxy', 'resume', 'skiphttperrorcheck')
_PS_WEB_WRITES = _fs('body', 'infile', 'outfile', 'form', 'custommethod',
                     'sessionvariable', 'passthru', 'resume', 'proxy')
_PS_PARAM = re.compile(r'^-[A-Za-z][\w]*(?::.*)?$')


def _ps_params(args: Sequence[str], value: FrozenSet[str],
               switch: FrozenSet[str]) -> Tuple[Dict[str, str], List[str], bool]:
    """(named parameters, positionals, saw an unknown parameter). PowerShell
    takes any unambiguous prefix of a parameter name, so a prefix of a known
    name is that name; a prefix of several is resolved to all of them, which
    only ever makes a call look more like a write."""
    value = value | _PS_COMMON_VALUE
    switch = switch | _PS_COMMON_SWITCH
    named: Dict[str, str] = {}
    positional: List[str] = []
    unknown = False
    want: List[str] = []
    for a in args:
        if want:
            for name in want:
                named[name] = a
            want = []
        elif _PS_PARAM.match(a):
            name, _, joined = a[1:].partition(':')
            name = name.lower()
            as_value = [v for v in value if v.startswith(name)]
            as_switch = [s for s in switch if s.startswith(name)]
            if not as_value and not as_switch:
                unknown = True
            for s in as_switch:
                named[s] = ''
            if as_value:
                if joined:
                    for v in as_value:
                        named[v] = joined
                else:
                    want = as_value
        else:
            positional.append(a)
    return named, positional, unknown


def _ps_paths(text: str) -> List[str]:
    return [p for p in (x.strip() for x in text.split(',')) if p]


def _ps_web(args: Sequence[str]) -> Verdict:
    named, positional, unknown = _ps_params(args, _PS_WEB_VALUE, _PS_WEB_SWITCH)
    if unknown or _PS_WEB_WRITES & named.keys():
        return _write('http:option')
    if named.get('method', 'get').lower() not in ('get', 'head'):
        return _write('http:method')
    target = named.get('uri') or (positional[0] if positional else '')
    v = url_kind(target) if target else None
    return v if v is not None else _write('http:url')


def _powershell(prog: str, word: str, args: List[str], ctx: _Ctx, depth: int) -> Verdict:
    raw = word.replace('\\', '/').rsplit('/', 1)[-1].lower()
    if raw in ('$psversiontable', '$psversiontable.psversion') and not args:
        return Verdict('live', 'version')
    if raw in ('curl.exe', 'where.exe'):
        return _program(prog, word, args, ctx, depth)
    name = _PS_ALIASES.get(prog, prog)
    if name in _PS_NEUTRAL:
        if name == 'set-location' and args:
            named, positional, _ = _ps_params(args, _fs('path', 'literalpath'), frozenset())
            target = named.get('path') or named.get('literalpath') or ''.join(positional[:1])
            if target:
                ctx.cwd = ctx.resolve(target)
        return Verdict(_NEUTRAL, name)
    if name in _PS_LIVE:
        return Verdict('live', _PS_LIVE[name])
    if name in _PS_LISTING:
        return ctx.listing([p for a in args if not _PS_PARAM.match(a) for p in _ps_paths(a)],
                           'fs:listing')
    if name == 'get-content':
        named, positional, unknown = _ps_params(args, _PS_GC_VALUE, _PS_GC_SWITCH)
        paths = _ps_paths(named.get('path', '')) + _ps_paths(named.get('literalpath', ''))
        if unknown:
            paths += [p for a in positional for p in _ps_paths(a)]
        elif not paths:
            paths = _ps_paths(''.join(positional[:1]))
        if not paths:
            return _write('shell:reads-unnamed-files')
        return ctx.operands(paths)
    if name == 'select-string':
        named, positional, unknown = _ps_params(args, _PS_SLS_VALUE, _PS_SLS_SWITCH)
        paths = _ps_paths(named.get('path', '')) + _ps_paths(named.get('literalpath', ''))
        rest = positional if 'pattern' in named else positional[1:]
        if unknown or not paths:
            paths += [p for a in rest for p in _ps_paths(a)]
        if not paths:
            return Verdict(_NEUTRAL, 'filter') if ctx.piped else _write(
                'shell:reads-unnamed-files')
        return ctx.operands(paths)
    if name in ('invoke-webrequest', 'invoke-restmethod'):
        return _ps_web(args)
    if prog in _PS_NOT_SHARED or prog in _PS_ALIASES:
        return _write('shell:unknown-command')
    return _program(prog, word, args, ctx, depth)


# one segment ----------------------------------------------------------------

def _segment(words: List[str], ctx: _Ctx, depth: int = 0) -> Verdict:
    """The verdict for one simple command, after unwrapping the few wrappers
    that run another command unchanged."""
    if depth > _MAX_DEPTH:
        return _write('shell:too-deep')
    if ctx.dialect == 'posix':
        while words and _ASSIGN.match(words[0]):
            if _ASSIGN_VOIDS.match(words[0]):
                return _write('shell:path-assignment')
            words = words[1:]
    if not words:
        return Verdict(_NEUTRAL, 'assignment')
    word, args = words[0], words[1:]
    if word[:1] in '$-' and not word.lower().startswith('$psversiontable'):
        return _write('shell:unknown-command')
    prog = _prog(word)
    if prog == 'timeout':
        i = 0
        while i < len(args) and args[i].startswith('-'):
            i += 2 if args[i] in ('-k', '-s', '--kill-after', '--signal') else 1
        if i < len(args) and _DURATION.match(args[i]):
            return _segment(args[i + 1:], ctx, depth + 1)
        return _write('shell:unknown-command')
    if prog == 'time':
        return _segment([a for a in args if a != '-p'], ctx, depth + 1)
    if prog == 'env' and ctx.dialect == 'posix':
        rest = list(args)
        while rest and _ASSIGN.match(rest[0]):
            if _ASSIGN_VOIDS.match(rest[0]):
                return _write('shell:path-assignment')
            rest = rest[1:]
        if not rest:
            return Verdict('live', 'host:info')
        if rest[0].startswith('-'):
            return _write('shell:unknown-command')
        return _segment(rest, ctx, depth + 1)
    if prog == 'export' and any(_ASSIGN_VOIDS.match(a) for a in args):
        return _write('shell:path-assignment')
    if prog == 'command' and ctx.dialect == 'posix':
        if args[:1] in (['-v'], ['-V']):
            return ctx.listing([], 'fs:listing', _ONE)
        return _segment(args, ctx, depth + 1)
    if ctx.dialect == 'powershell':
        return _powershell(prog, word, args, ctx, depth)
    return _program(prog, word, args, ctx, depth)


class SegmentTrace(NamedTuple):
    op: str          # the operator before this segment: '', ';', '&&', '||', '|'
    command: str     # its first word
    kind: str        # a kind, or 'neutral'
    rule: str


def _walk(command: str, dialect: str,
          memory_dirs: Sequence[str]) -> Tuple[List[SegmentTrace], List[Verdict]]:
    lex = _lex_powershell if dialect == 'powershell' else _lex_posix
    ctx = _Ctx(dialect, memory_dirs)
    traces: List[SegmentTrace] = []
    verdicts: List[Verdict] = []
    for op, words in lex(command):
        ctx.piped = op == '|'
        v = _segment(words, ctx)
        traces.append(SegmentTrace(op, words[0], v.kind, v.rule))
        verdicts.append(v)
    return traces, verdicts


def shell_segments(command: str, dialect: str = 'posix',
                   memory_dirs: Sequence[str] = ()) -> List[SegmentTrace]:
    """Each simple command of `command` with the rule that filed it. Empty
    when the whole command is refused before it is split (see `shell_kind`
    for that rule). The place to look when a command is filed wrongly."""
    if not isinstance(command, str) or len(command) > MAX_COMMAND:
        return []
    try:
        return _walk(command, dialect, memory_dirs)[0]
    except _Bail:
        return []


def shell_kind(command: str, dialect: str = 'posix',
               memory_dirs: Sequence[str] = ()) -> Verdict:
    """The kind of a whole shell command.

    Every simple command in it must be a known read, or a no-op such as `cd`
    and `echo`. One write, one unknown program, or anything this module does
    not look inside makes the whole call `self-write`: the result text cannot
    be split into the part a read produced and the part a write produced.
    """
    if not isinstance(command, str) or not command.strip():
        return _write('shell:empty')
    if len(command) > MAX_COMMAND:
        return _write('shell:too-long')
    try:
        traces, verdicts = _walk(command, dialect, memory_dirs)
    except _Bail as bail:
        return _write(bail.rule)
    for v in verdicts:
        if v.kind == 'self-write':
            return _write(v.rule)
    probes = [v for v in verdicts if v.kind != _NEUTRAL]
    if not probes:
        return _write('shell:no-probe')
    # The exit status is the last pipeline's last stage. It is an answer only
    # when nothing before that pipeline could have set it: no && or ||.
    answers: FrozenSet[int] = frozenset()
    if not any(t.op in ('&&', '||') for t in traces):
        answers = verdicts[-1].answers
    v = _combine(probes)
    return Verdict(v.kind, v.rule, answers)


# ── tools: the kind of one call, by its tool and input ──────────────────────

_WRITE_TOOLS = _fs('Write', 'Edit', 'MultiEdit', 'NotebookEdit')
_EXTERNAL_TOOLS = _fs('WebFetch', 'WebSearch')
_MCP_READ_VERB = re.compile(r'^(?:get|list|search|read|fetch|find|describe|query)(?:_|$)')
# An MCP read is `live` only for a server named here: one that answers with
# the current state of a system of record. Every other server's read is
# `external`, which counts for less.
_MCP_LIVE_SERVERS = _fs('github')
_MCP_MEMORY_READ = _fs('mem_search', 'mem_context', 'mem_get_observation', 'mem_timeline',
                       'mem_stats', 'mem_current_project', 'mem_compare', 'mem_doctor')
_MCP_FS_READ = _fs('read_file', 'read_text_file', 'read_multiple_files', 'read_media_file')
_MCP_FS_LIST = _fs('list_directory', 'list_directory_with_sizes', 'directory_tree',
                   'search_files', 'get_file_info', 'list_allowed_directories')


def _strings(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str)]
    return []


def _mcp_kind(name: str, inp: Dict[str, Any], memory_dirs: Sequence[str]) -> Verdict:
    parts = name.split('__')
    server, tool = (parts[1].lower(), parts[-1].lower()) if len(parts) >= 3 else ('', '')
    if 'engram' in server or tool.startswith('mem_'):
        return (Verdict('memory', 'mcp:memory') if tool in _MCP_MEMORY_READ
                else _write('mcp:write'))
    if server == 'filesystem':
        paths = _strings(inp.get('path')) + _strings(inp.get('paths'))
        if tool in _MCP_FS_READ and paths:
            v = _combine([path_kind(p, memory_dirs) for p in paths])
            return Verdict(v.kind, v.rule)
        if tool in _MCP_FS_LIST:
            if any(is_memory_path(p, memory_dirs) for p in paths):
                return Verdict('memory', 'fs:memory-listing')
            return Verdict('file-state', 'fs:listing')
        return _write('mcp:write')
    if not _MCP_READ_VERB.match(tool):
        return _write('mcp:not-a-read')
    if server in _MCP_LIVE_SERVERS:
        return Verdict('live', 'mcp:live-read')
    return Verdict('external', 'mcp:read')


def kind_of(tool: str, tool_input: Any, memory_dirs: Sequence[str] = ()) -> Verdict:
    """The kind of one tool call from its tool name and input alone (spec 5).
    A tool this module does not know is `self-write`."""
    inp: Dict[str, Any] = tool_input if isinstance(tool_input, dict) else {}
    if tool in SHELL_TOOLS:
        command = inp.get('command')
        if not isinstance(command, str):
            return _write('shell:empty')
        return shell_kind(command, SHELL_TOOLS[tool], memory_dirs)
    if tool == 'Read':
        path = inp.get('file_path')
        return path_kind(path, memory_dirs) if isinstance(path, str) and path else _write(
            'read:no-path')
    if tool in ('Grep', 'Glob'):
        where = inp.get('path')
        path = where if isinstance(where, str) else ''
        if tool == 'Glob':
            pattern = inp.get('pattern')
            names = [path, pattern if isinstance(pattern, str) else '']
            return (Verdict('memory', 'fs:memory-listing')
                    if any(is_memory_path(p, memory_dirs) for p in names if p)
                    else Verdict('file-state', 'fs:listing'))
        scope = [s for s in (inp.get('glob'), inp.get('type')) if isinstance(s, str)]
        if path:
            v = _operand_kind(path, memory_dirs)
        else:
            v = Verdict('code', 'search:code')
        if v.kind == 'code' and scope and all(
                s.lower().rsplit('.', 1)[-1] in _DOC_EXTS for s in scope):
            return Verdict('doc', 'search:doc')
        return Verdict(v.kind, v.rule)
    if tool in _WRITE_TOOLS:
        return _write('tool:write')
    if tool in _EXTERNAL_TOOLS:
        return Verdict('external', 'tool:web')
    if tool.startswith('mcp__'):
        return _mcp_kind(tool, inp, memory_dirs)
    return _write('tool:unknown')


# ── input_summary: the one piece of evidence text an agent is shown ─────────

Redactor = Callable[[str], str]

_URL_USERINFO = re.compile(r'(?<=://)[^\s/@:]{1,256}:[^\s/@]{1,256}@')
_SECRET_WORD = (r'(?:pass(?:word|wd)?|pwd|secret|token|api[_-]?key|access[_-]?key'
                r'|auth(?!ors?\b)|credential|cookie|signature|session[_-]?id)')
_KEY_VALUE = re.compile(
    r'(?i)([\w-]{0,40}' + _SECRET_WORD + r'[\w-]{0,40}["\']?\s{0,3}[=:]\s{0,3}["\']?)'
    r'([^\s"\'&;|,)]{1,512})')
_FLAG_VALUE = re.compile(
    r'(?i)((?:^|\s)--?[\w-]{0,40}' + _SECRET_WORD + r'[\w-]{0,40}\s{1,3}["\']?)'
    r'([^\s"\'-][^\s"\']{0,511})')
_USER_FLAG = re.compile(r'((?:^|\s)(?:-u|--user)\s{1,3}["\']?)([^\s"\']{1,512})')
_AUTH_HEADER = re.compile(
    r'(?i)\b((?:proxy-)?authorization|cookie|set-cookie|x-[\w-]{0,40}(?:key|token|auth)'
    r'[\w-]{0,40})(\s{0,3}:\s{0,3})[^"\'\n]{1,512}')
_OPAQUE = re.compile(r'[A-Za-z0-9_+=-]{32,}')
_SPACE = re.compile(r'\s+')
_CONTROL = re.compile(r'[\x00-\x08\x0b-\x1f\x7f]')
REDACTED = '[redacted]'


def _opaque(m: 're.Match[str]') -> str:
    """A long unbroken run with upper case, lower case and digits is a token.
    A commit id (lower-case hex) is not, and is the anchor a reader needs."""
    s = m.group(0)
    if any(c.isupper() for c in s) and any(c.islower() for c in s) and any(
            c.isdigit() for c in s):
        return REDACTED
    return s


def scrub(text: str, redact: Optional[Redactor] = None) -> str:
    """`text` with anything that looks like a credential replaced.

    Two layers. `redact` is the vault's own redactor
    (`mc.secrets_store.redact`), passed in by the caller because it reads the
    audit log and this module reads nothing; it knows the real values. The
    shapes here catch what the vault never dispensed: a token typed into a
    command, a password in a URL, an Authorization header. Over-masking is
    harmless: this text is a label, and matching never uses it."""
    if redact is not None:
        text = redact(text)
    text = TOKEN_PREFIXES.sub('[redacted:token]', text)
    text = _URL_USERINFO.sub(REDACTED + '@', text)
    text = _AUTH_HEADER.sub(lambda m: m.group(1) + m.group(2) + REDACTED, text)
    text = _KEY_VALUE.sub(lambda m: m.group(1) + REDACTED, text)
    text = _FLAG_VALUE.sub(lambda m: m.group(1) + REDACTED, text)
    text = _USER_FLAG.sub(lambda m: m.group(1) + REDACTED, text)
    return _OPAQUE.sub(_opaque, text)


def _input_text(tool: str, inp: Dict[str, Any]) -> str:
    """The text of a call's input: what a matcher searches and what the
    summary is cut from."""
    def s(key: str) -> str:
        v = inp.get(key)
        return v if isinstance(v, str) else ''
    if tool in SHELL_TOOLS:
        return s('command')
    if tool in ('Read', 'Write', 'Edit', 'MultiEdit'):
        return s('file_path')
    if tool == 'NotebookEdit':
        return s('notebook_path')
    if tool == 'Grep':
        where = s('path') or s('glob') or '.'
        return '%s in %s' % (s('pattern'), where)
    if tool == 'Glob':
        return '%s in %s' % (s('pattern'), s('path') or '.')
    if tool == 'WebFetch':
        return s('url')
    if tool == 'WebSearch':
        return s('query')
    try:
        return json.dumps(inp, ensure_ascii=False, sort_keys=True) if inp else ''
    except (TypeError, ValueError):
        return ''


def summarize_input(tool: str, tool_input: Any, redact: Optional[Redactor] = None) -> str:
    """At most SUMMARY_CAP characters of a call's input, scrubbed BEFORE it is
    cut: a token cut in half no longer has a token's shape, and half a secret
    is still a secret."""
    inp: Dict[str, Any] = tool_input if isinstance(tool_input, dict) else {}
    text = _input_text(tool, inp)
    if len(text) > _SCRUB_WINDOW:
        # Scrub a window, not a 5 MB heredoc. Cut at whitespace so the window
        # never ends inside a token.
        text = text[:_SCRUB_WINDOW]
        cut = max(text.rfind(' '), text.rfind('\n'), text.rfind('\t'))
        text = text[:cut] if cut > 0 else ''
    text = _SPACE.sub(' ', _CONTROL.sub('', scrub(text, redact))).strip()
    if len(text) > SUMMARY_CAP:
        text = text[:SUMMARY_CAP - 1].rstrip() + '\u2026'
    return text


# ── results: the hash of what the agent saw ─────────────────────────────────

def _bytes(text: str) -> bytes:
    return text.encode('utf-8', 'surrogatepass')


def result_digest(content: Any) -> Tuple[str, int, str]:
    """(sha256, length, text) of a tool result exactly as the transcript holds
    it: no cap, no strip.

    A string is hashed as its UTF-8 bytes. A list of blocks is hashed block by
    block with a newline between: a text block as its text, anything else (an
    image) as its canonical JSON. So a result of text blocks hashes the same
    as that text in one string, and an image changes the hash without its
    bytes being kept. `length` and `text` cover the text blocks only.
    """
    h = hashlib.sha256()
    if isinstance(content, str):
        h.update(_bytes(content))
        return h.hexdigest(), len(content), content
    if isinstance(content, list):
        texts: List[str] = []
        for i, block in enumerate(content):
            if i:
                h.update(b'\n')
            if (isinstance(block, dict) and block.get('type') == 'text'
                    and isinstance(block.get('text'), str)):
                texts.append(block['text'])
                h.update(_bytes(block['text']))
            else:
                h.update(_bytes(json.dumps(block, sort_keys=True, ensure_ascii=False,
                                           separators=(',', ':'))))
        text = '\n'.join(texts)
        return h.hexdigest(), len(text), text
    if content is not None:
        h.update(_bytes(json.dumps(content, sort_keys=True, ensure_ascii=False,
                                   separators=(',', ':'))))
    return h.hexdigest(), 0, ''


_EXIT_CODE = re.compile(r'Exit code (\d{1,5})\b')
_TIMESTAMP = re.compile(r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|[+-]\d\d:?\d\d)?$')


def _at(stamp: Any) -> Optional[str]:
    """A transcript timestamp as UTC seconds, or None. Never a guess."""
    if not isinstance(stamp, str) or not _TIMESTAMP.match(stamp):
        return None
    text = re.sub(r'\.\d+', '', stamp).replace('Z', '+00:00')
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def settle(verdict: Verdict, has_result: bool, is_error: bool,
           rc: Optional[int], not_run: bool = False,
           background: bool = False) -> Verdict:
    """The final kind once the outcome is known. A call that produced no
    result the agent could read observed nothing, whatever it would have been:

    no-result   the transcript holds no result for the call
    background  the result is a job id, not the command's output
    not-run     refused by a permission rule or a hook, interrupted, or the
                tool itself errored
    failed      a shell command exited non-zero, and that exit code is not
                one of the probe's own answers
    """
    if verdict.kind == 'self-write':
        return verdict
    if not has_result:
        return _write('no-result')
    if background:
        return _write('background')
    if not_run or (is_error and rc is None):
        return _write('not-run')
    if rc and rc not in verdict.answers:
        return _write('failed')
    return verdict


# ── Claude .jsonl ───────────────────────────────────────────────────────────

class _Call(NamedTuple):
    n: int
    tool: str
    inp: Dict[str, Any]
    at: Any
    line: int


def build_index(lines: Iterable[Any], provider: str = 'claude',
                memory_dirs: Sequence[str] = (), redact: Optional[Redactor] = None,
                keep_text: bool = True) -> EvidenceIndex:
    """The observations of one session, in call order.

    `lines` are the raw lines of the provider transcript, whole or a delta
    from a checkpoint offset. A result whose call is outside the lines is
    counted in `stats['orphan_results']` and not indexed: without the call
    there is no tool and no input to decide a kind from.

    `memory_dirs` are the memory directories on this install; `redact` is
    `mc.secrets_store.redact`. Both are passed in so this module reads
    nothing. `keep_text=False` drops `input_text` and `result_text` once the
    hash is taken, for a caller that only stores records.
    """
    stats = {'lines': 0, 'unparseable': 0, 'sidechain': 0, 'calls': 0,
             'duplicate_calls': 0, 'orphan_results': 0, 'duplicate_results': 0}
    if provider != 'claude':
        return EvidenceIndex(provider, False, UNSUPPORTED_NOTE, [], stats)
    pending: Dict[str, _Call] = {}
    seen: set = set()
    slots: List[Optional[Observation]] = []

    def observe(call_id: str, call: _Call, result: Optional[Dict[str, Any]],
                record: Dict[str, Any], line: int) -> Observation:
        verdict = kind_of(call.tool, call.inp, memory_dirs)
        shell = call.tool in SHELL_TOOLS
        sha: Optional[str] = None
        length: Optional[int] = None
        rc: Optional[int] = None
        text = ''
        is_error = not_run = background = False
        if result is not None:
            sha, length, text = result_digest(result.get('content'))
            is_error = result.get('is_error') is True
            if shell:
                m = _EXIT_CODE.match(text) if is_error else None
                rc = int(m.group(1)) if m else (None if is_error else 0)
            seen_result = record.get('toolUseResult')
            if isinstance(seen_result, dict):
                not_run = seen_result.get('interrupted') is True
                background = bool(seen_result.get('backgroundTaskId'))
            not_run = not_run or bool(record.get('toolDenialKind'))
        background = background or call.inp.get('run_in_background') is True
        final = settle(verdict, result is not None, is_error, rc,
                       not_run, background)
        return Observation(
            n=call.n, tool_use_id=call_id,
            at=_at(record.get('timestamp') if result is not None else call.at) or _at(call.at),
            tool=call.tool, input_summary=summarize_input(call.tool, call.inp, redact),
            kind=final.kind, result_sha256=sha, result_len=length, rc=rc,
            rule=final.rule, line=line,
            input_text=_input_text(call.tool, call.inp) if keep_text else '',
            result_text=text if keep_text else '')

    for line_no, raw in enumerate(lines):
        stats['lines'] += 1
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode('utf-8', 'replace')
        if not isinstance(raw, str) or ('tool_use' not in raw and 'tool_result' not in raw):
            continue
        try:
            rec = json.loads(raw)
        except (ValueError, RecursionError):
            stats['unparseable'] += 1
            continue
        # Only conversation records. `api-request-blob` records copy the same
        # tool blocks and would count every call twice.
        if not isinstance(rec, dict) or rec.get('type') not in ('user', 'assistant'):
            continue
        msg = rec.get('message')
        content = msg.get('content') if isinstance(msg, dict) else None
        if not isinstance(content, list):
            continue
        if rec.get('isSidechain') is True:
            # A sub-agent's calls: this session's agent saw its report, not these.
            stats['sidechain'] += 1
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get('type')
            if btype == 'tool_use' and rec['type'] == 'assistant':
                call_id, name = block.get('id'), block.get('name')
                if not isinstance(call_id, str) or not call_id or not isinstance(name, str):
                    continue
                if call_id in seen:
                    stats['duplicate_calls'] += 1
                    continue
                seen.add(call_id)
                inp = block.get('input')
                slots.append(None)
                pending[call_id] = _Call(len(slots), name,
                                         inp if isinstance(inp, dict) else {},
                                         rec.get('timestamp'), line_no)
            elif btype == 'tool_result' and rec['type'] == 'user':
                call_id = block.get('tool_use_id')
                if not isinstance(call_id, str) or call_id not in seen:
                    stats['orphan_results'] += 1
                    continue
                call = pending.pop(call_id, None)
                if call is None:
                    stats['duplicate_results'] += 1
                    continue
                slots[call.n - 1] = observe(call_id, call, block, rec, line_no)
    for call_id, call in pending.items():
        slots[call.n - 1] = observe(call_id, call, None, {}, call.line)
    observations = [o for o in slots if o is not None]
    stats['calls'] = len(observations)
    return EvidenceIndex('claude', True, '', observations, stats)
