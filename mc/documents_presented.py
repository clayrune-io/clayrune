"""Documents an agent PRESENTED to a person in a chat (MC-1302).

Ron, 2026-12-24: the Documents menu is for plans, drafts, and "any document an
agent generated which was presented on the main chat interface". Listing every
`.md` an agent ever wrote was the wrong thing, and it missed files written
through a shell or landed by a merge.

Two halves:

  * ``ChatCollector`` reads one transcript (inside the single scan pass, and
    cached with it) and notes which documents the agent's own visible replies
    linked with ``[file:...]`` or named by full path, plus a few facts about the
    chat. Tool calls, tool output, user text and subagent lines are never read
    for paths.
  * ``presented_rows`` decides, per request, which of those chats a person takes
    part in (trigger type can change after the transcript was scanned) and which
    files still exist and may be listed.

Engines read: Claude, Codex, Qwen. Gemini, Kiro (no transcript file), OpenCode
and Goose (one SQLite database) and Aider (one history file with no chat
identity) are not read, so documents presented only there are not listed.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from mc.core import _log, time_ago
from mc.harness_text import strip_system_reminders
from mc.helper_chat_openings import is_helper_opening

EXTS = ('md', 'markdown', 'txt', 'html', 'htm', 'pdf', 'docx', 'doc', 'odt', 'rtf',
        'pptx', 'ppt', 'xlsx', 'xls')
_EXT = '(?:' + '|'.join(sorted(EXTS, key=len, reverse=True)) + ')'

_MARKER_RE = re.compile(r'\[file:([^\]|\n]+?)\s*(?:\|([^\]\n]*))?\]')
# A full path in backticks or quotes may contain spaces; a bare one may not.
_QUOTED_RE = re.compile(
    r'[`"]((?:[A-Za-z]:[\\/]|~[\\/]|/)[^`"\n]+?\.' + _EXT + r')(?::\d+)?[`"]', re.I)
_BARE_RE = re.compile(
    r'(?<![\w/\\.:~-])((?:[A-Za-z]:[\\/]|~[\\/]|/)[^\s`"\'<>|*?\[\](){}]+?\.' + _EXT
    + r')(?![\w\\/-]|\.\w)', re.I)
# cheap test on a raw transcript line before paying for json.loads
_MAYBE_RE = re.compile(r'\[file:|\.' + _EXT + r'\b', re.I)
_SID_RE = re.compile(r'/api/floor/figure/([0-9a-f]{12})/|/agent/([0-9a-f]{12})/job')
_ENTRYPOINT_RE = re.compile(r'"entrypoint"\s*:\s*"([^"]*)"')
# First user message of a run no person started. Only consulted for chats with
# no recorded trigger type.
_MACHINE_RE = re.compile(
    r'\s*(?:\[Steward cycle\]|\[Position review\]|\[Scheduled|You are |'
    r'From \w+ \([^)\n]{0,60}session )')

# A path merely NAMED under one of these does not count; a [file:] link does.
_WORKING_DIRS = {'_journal', '_scratch', 'data', 'node_modules', 'build', 'dist',
                 'venv', 'target', 'vendor', '__pycache__'}
# .html under these is source code, not a document, unless it was linked.
_CODE_DIRS = {'static', 'templates', 'src', 'public', 'tests', 'test', 'mc', 'tools',
              'installer'}
_PERSON_TRIGGERS = {'', 'manual'}


def find_refs(text: str) -> List[tuple]:
    """[(path, label, linked)] for the documents a reply links or names."""
    out: List[tuple] = []
    text = strip_system_reminders(text)

    def _take_marker(m):
        path = m.group(1).strip().strip('`"')
        if path.rsplit('.', 1)[-1].lower() in EXTS:
            out.append((path, (m.group(2) or '').strip(), True))
        return ' '

    rest = _MARKER_RE.sub(_take_marker, text)

    def _take_named(m):
        out.append((m.group(1), '', False))
        return ' '

    rest = _QUOTED_RE.sub(_take_named, rest)
    _BARE_RE.sub(_take_named, rest)
    return out


# ── reading one transcript ───────────────────────────────────────────────────

class ChatCollector:
    """Feed every raw line of one transcript; `hits()` is what gets cached."""

    def __init__(self, engine: str, conversation_id: str, *, worktree: bool = False,
                 subagent: bool = False):
        self.engine = engine
        self.conversation_id = conversation_id
        self.worktree = worktree
        self.subagent = subagent
        self.sid = ''
        self.entrypoint = ''
        self.snapshot = False
        self.machine: Optional[bool] = None
        self._refs: Dict[str, Dict[str, Any]] = {}

    def feed(self, line: str) -> None:
        if self.subagent:
            return  # a subagent's replies go to the agent that started it
        getattr(self, '_' + self.engine)(line)

    def _reply(self, text: str, ts: str) -> None:
        for path, label, linked in find_refs(text):
            ref = self._refs.setdefault(path, {'path': path, 'tool': 'presented', 'label': '',
                                               'ts': '', 'linked_ts': '',
                                               'session_id': self.conversation_id})
            ref['ts'] = max(ref['ts'], ts)
            if linked:
                ref['linked_ts'] = max(ref['linked_ts'], ts)
                ref['label'] = label or ref['label']

    def _first_user(self, text: str) -> None:
        if self.machine is None and text.strip():
            self.machine = is_helper_opening(text) or bool(_MACHINE_RE.match(text))

    @staticmethod
    def _load(line: str) -> Optional[Dict[str, Any]]:
        try:
            obj = json.loads(line)
        except ValueError:
            return None
        return obj if isinstance(obj, dict) else None

    def _claude(self, line: str) -> None:
        if not self.entrypoint and '"entrypoint"' in line:
            m = _ENTRYPOINT_RE.search(line)
            self.entrypoint = m.group(1) if m else ''
        if not self.sid and '"prompt_snapshot"' in line:
            self.snapshot = True
            m = _SID_RE.search(line)
            self.sid = (m.group(1) or m.group(2)) if m else ''
        wants_first = self.machine is None and '"user"' in line and 'tool_result' not in line
        wants_reply = '"assistant"' in line and '"text"' in line and _MAYBE_RE.search(line)
        if not (wants_first or wants_reply):
            return
        obj = self._load(line)
        if not obj or obj.get('isSidechain') or obj.get('isMeta'):
            return
        message = obj.get('message')
        content = message.get('content') if isinstance(message, dict) else None
        if obj.get('type') == 'user':
            self._first_user(content if isinstance(content, str) else _join(content, 'text'))
        elif obj.get('type') == 'assistant' and wants_reply:
            text = _join(content, 'text')
            if text:
                self._reply(text, str(obj.get('timestamp') or ''))

    def _codex(self, line: str) -> None:
        if not self.sid and ('session_meta' in line or '"developer"' in line):
            m = _SID_RE.search(line)
            self.sid = (m.group(1) or m.group(2)) if m else ''
        if 'session_meta' in line:
            payload = (self._load(line) or {}).get('payload')
            if isinstance(payload, dict):
                self.entrypoint = str(payload.get('originator') or '')
                source = payload.get('source')
                if isinstance(source, dict) and 'subagent' in source:
                    self.subagent = True
            return
        wants_first = self.machine is None and '"user"' in line
        wants_reply = '"assistant"' in line and _MAYBE_RE.search(line)
        if not (wants_first or wants_reply) or 'response_item' not in line:
            return
        obj = self._load(line)
        payload = obj.get('payload') if obj else None
        if not obj or obj.get('type') != 'response_item' or not isinstance(payload, dict):
            return
        if payload.get('type') != 'message':
            return
        if payload.get('role') == 'user':
            text = _join(payload.get('content'), 'input_text')
            if not text.lstrip().startswith(('<', '# AGENTS.md')):  # injected context
                self._first_user(text)
        elif payload.get('role') == 'assistant':
            self._reply(_join(payload.get('content'), 'output_text'),
                        str(obj.get('timestamp') or ''))

    def _qwen(self, line: str) -> None:
        wants_first = self.machine is None and '"user"' in line
        wants_reply = '"assistant"' in line and _MAYBE_RE.search(line)
        if not (wants_first or wants_reply):
            return
        obj = self._load(line)
        message = obj.get('message') if obj else None
        if not obj or not isinstance(message, dict):
            return
        parts = [p for p in message.get('parts') or []
                 if isinstance(p, dict) and not p.get('thought')]
        text = '\n'.join(str(p['text']) for p in parts if p.get('text'))
        if obj.get('type') == 'user':
            self._first_user(text)
        elif obj.get('type') == 'assistant':
            self._reply(text, str(obj.get('timestamp') or ''))

    def hits(self) -> List[Dict[str, Any]]:
        """Cache records: one 'chat' record then the refs. [] when nothing was
        presented, so most transcripts add nothing to the cache file."""
        if not self._refs or self.subagent:
            return []
        chat = {'path': '', 'tool': 'chat', 'engine': self.engine,
                'session_id': self.conversation_id, 'sid': self.sid,
                'entrypoint': self.entrypoint, 'snapshot': self.snapshot,
                'machine': bool(self.machine), 'worktree': self.worktree}
        return [chat, *self._refs.values()]


def _join(content: Any, kind: str) -> str:
    if not isinstance(content, list):
        return ''
    return '\n'.join(str(b.get('text') or '') for b in content
                     if isinstance(b, dict) and b.get('type') == kind)


def split_hits(hits: Iterable[Dict[str, Any]]) -> tuple:
    """(written hits, chat or None) from one transcript's cache records."""
    written: List[Dict[str, Any]] = []
    chat: Optional[Dict[str, Any]] = None
    refs: List[Dict[str, Any]] = []
    for h in hits:
        tool = h.get('tool')
        if tool == 'chat':
            chat = h
        elif tool == 'presented':
            refs.append(h)
        else:
            written.append(h)
    return written, ({**chat, 'refs': refs} if chat else None)


# ── Codex and Qwen transcripts (Claude's are read by ClaudeRuntime) ──────────

_codex_cwd: Dict[str, str] = {}   # rollout path -> cwd; line 1 never changes


def _codex_files(project_path: str) -> Iterable[tuple]:
    from mc import agent_runtime as art
    agents = os.path.normcase(os.path.join(project_path, '.clayrune', 'agents') + os.sep)
    mine: Dict[str, int] = {}   # cwd -> 0 no, 1 project, 2 agent worktree
    for f in art._codex_rollout_files():
        key = str(f)
        cwd = _codex_cwd.get(key)
        if cwd is None:
            cwd = art._codex_read_meta(f)[0] or ''
            if cwd:
                _codex_cwd[key] = cwd
        if not cwd:
            continue
        if cwd not in mine:
            if art._codex_same_path(cwd, project_path):
                mine[cwd] = 1
            else:
                mine[cwd] = 2 if os.path.normcase(cwd).startswith(agents) else 0
        if not mine[cwd]:
            continue
        thread = re.search(r'([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\.jsonl', f.name)
        if thread:
            yield f, thread.group(1), mine[cwd] == 2, art.open_codex_rollout


def qwen_home() -> Path:
    home = os.environ.get('USERPROFILE') or os.environ.get('HOME') or str(Path.home())
    return Path(home) / '.qwen' / 'projects'


def _qwen_files(project_path: str) -> Iterable[tuple]:
    from mc import agent_runtime as art
    home = qwen_home()

    def _open(f):
        return open(f, 'r', encoding='utf-8', errors='replace')

    for enc in art.ClaudeRuntime._encoded_dir_candidates(project_path):
        enc = enc.lower()
        dirs = [(home / enc, False)]
        try:
            dirs += [(d, True) for d in home.glob(f'{enc}--clayrune-agents-*')]
        except OSError as e:
            _log(f'[documents] cannot list qwen chats: {e}')
        for d, worktree in dirs:
            for f in (d / 'chats').glob('*.jsonl'):
                yield f, f.stem, worktree, _open


def scan_other_engines(project_path: str, cache: Dict[str, Any], touched: set,
                       pace: Callable[[float], None]) -> tuple:
    """(chats, parsed count) for this project's Codex and Qwen transcripts,
    cached by (mtime, size) in the same dict as Claude's."""
    chats: List[Dict[str, Any]] = []
    parsed = 0
    for engine, lister in (('codex', _codex_files), ('qwen', _qwen_files)):
        try:
            files = list(lister(project_path))
        except OSError as e:
            _log(f'[documents] cannot list {engine} chats: {e}')
            continue
        for f, conversation_id, worktree, opener in files:
            key = str(f)
            if key in touched:
                continue
            try:
                st = f.stat()
            except OSError:
                continue
            touched.add(key)
            cached = cache.get(key)
            if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
                hits = cached[2]
            else:
                began = time.monotonic()
                collector = ChatCollector(engine, conversation_id, worktree=worktree)
                try:
                    with opener(f) as fh:
                        for line in fh:
                            collector.feed(line)
                except Exception as e:  # zstd raises its own type on a torn file
                    _log(f'[documents] failed to read {f.name}: {e}')
                    continue
                hits = collector.hits()
                cache[key] = (st.st_mtime, st.st_size, hits)
                parsed += 1
                pace(time.monotonic() - began)
            chat = split_hits(hits)[1]
            if chat:
                chats.append(chat)
    return chats, parsed


# ── which chats had a person in them ─────────────────────────────────────────

def session_facts(db_file: Path, project_id: str) -> List[Dict[str, Any]]:
    """Trigger types from the usage ledger, which outlives the 500-run log."""
    if not db_file.is_file():
        return []
    try:
        conn = sqlite3.connect(db_file.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)
        try:
            rows = conn.execute('SELECT session_id, trigger_type FROM session_fact '
                                'WHERE project_id = ?', (project_id,)).fetchall()
        finally:
            conn.close()
    except (sqlite3.Error, OSError, ValueError) as e:
        _log(f'[documents] could not read the usage ledger: {e}')
        return []
    return [{'session_id': s, 'trigger_type': t} for s, t in rows]


def session_index(facts: Iterable[Dict[str, Any]], log: Iterable[Dict[str, Any]],
                  live: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Every id a chat goes by -> what is on record about it. Later sources
    override: ledger, then agent log, then the live session."""
    index: Dict[str, Dict[str, Any]] = {}
    for rows in (facts, log, live):
        for row in rows:
            sid = str(row.get('session_id') or '')
            ids = [sid, row.get('claude_session_id'), row.get('provider_session_id'),
                   *(row.get('claude_session_ids') or [])]
            ids = [i for i in ids if i]
            if not ids:
                continue
            info = next((index[i] for i in ids if i in index), None)
            if info is None:
                info = {'sid': sid, 'trigger': None, 'source': '', 'joined': False,
                        'incognito': False}
            if row.get('trigger_type') is not None:
                info['trigger'] = str(row['trigger_type'])
            info['source'] = row.get('source') or info['source']
            info['joined'] = info['joined'] or bool(row.get('human_joined'))
            info['incognito'] = info['incognito'] or bool(row.get('incognito'))
            for i in ids:
                index[i] = info
    return index


def person_took_part(chat: Dict[str, Any], info: Optional[Dict[str, Any]]) -> bool:
    if info:
        if info['incognito']:
            return False
        if info['joined']:
            return True
        if info['trigger'] is not None:
            return info['trigger'] in _PERSON_TRIGGERS and info['source'] != 'agent'
    # Nothing on record (older than the ledger, or not run through Clayrune).
    if chat.get('machine'):
        return False
    entry = chat.get('entrypoint') or ''
    if chat['engine'] == 'claude':
        if entry == 'cli':
            return True               # someone typing in a terminal
        if chat.get('snapshot') and not chat.get('sid'):
            return False              # one-off helper call, no chat behind it
    elif chat['engine'] == 'codex':
        if not chat.get('sid'):
            return bool(entry) and entry != 'codex_exec'
    else:
        return False                  # qwen: only chats on record
    return not chat.get('worktree')   # worktrees are where dispatched agents run


# ── rows ─────────────────────────────────────────────────────────────────────

def _inside(real: str, root: str) -> bool:
    rn, ar = os.path.normcase(real), os.path.normcase(root)
    return rn == ar or rn.startswith(ar + os.sep)


def worktree_relative(real: str, root: str) -> str:
    """'docs/X.md' for `<root>/.clayrune/agents/<id>/docs/X.md`, else ''."""
    if not _inside(real, root):
        return ''
    parts = Path(os.path.relpath(real, root)).parts
    if len(parts) < 4 or parts[0].lower() != '.clayrune' or parts[1].lower() != 'agents':
        return ''
    return os.path.join(*parts[3:])


def _only_counts_linked(path: str, root: str) -> bool:
    """Is this somewhere a bare mention is just an agent talking about its work?"""
    if not _inside(path, root):
        return False
    parts = [p.lower() for p in Path(os.path.relpath(path, root)).parts]
    name, folders = parts[-1], parts[:-1]
    if any(f in _WORKING_DIRS or f.startswith('.') for f in folders):
        return True
    if name.startswith('requirements') and name.endswith('.txt'):
        return True
    return name.endswith(('.html', '.htm')) and any(f in _CODE_DIRS for f in folders)


def presented_rows(root: str, chats: Iterable[Dict[str, Any]], *,
                   index: Dict[str, Dict[str, Any]], incognito_ids: Optional[Iterable[str]],
                   allowed_roots: Iterable[str], is_secret: Callable[[str], Any],
                   is_plan: Callable[[str], Any],
                   title_for: Callable[[Path], str]) -> Dict[str, Dict[str, Any]]:
    """{normcased realpath: row} for every listable document a person was shown.

    `root` is the project's realpath. `incognito_ids` None means the incognito
    registry could not be read: nothing is listed (fail closed).
    """
    if not root or incognito_ids is None:
        return {}
    hidden = set(incognito_ids)
    allowed = [os.path.realpath(a) for a in allowed_roots] + [root]
    found: Dict[str, Dict[str, Any]] = {}
    seen_files: Dict[str, str] = {}   # path as written -> listable realpath, or ''

    def resolve(written: str) -> str:
        if written not in seen_files:
            seen_files[written] = ''
            try:
                path = os.path.expanduser(written)
                if not os.path.isabs(path):
                    path = os.path.join(root, path)
                path = os.path.abspath(path)
                rel = worktree_relative(path, root)
                if rel and os.path.isfile(os.path.join(root, rel)):
                    path = os.path.join(root, rel)   # merged since: the project's file
                real = os.path.realpath(path)
                if (os.path.isfile(real) and any(_inside(real, a) for a in allowed)
                        and not is_secret(real)):
                    seen_files[written] = real
            except (OSError, ValueError):
                pass
        return seen_files[written]

    for chat in chats:
        conversation = chat['session_id']
        info = index.get(conversation) or index.get(chat.get('sid') or '')
        sid = (info or {}).get('sid') or chat.get('sid') or ''
        if conversation in hidden or not person_took_part(chat, info):
            continue
        for ref in chat['refs']:
            written = ref['path']
            ts = ref['ts']
            plain_only_linked = _only_counts_linked(
                os.path.abspath(os.path.expanduser(written)), root)
            if plain_only_linked:
                ts = ref['linked_ts']
                if not ts:
                    continue
            real = resolve(written)
            if not real:
                continue
            key = os.path.normcase(real)
            row = found.get(key)
            if row is None:
                row = found[key] = {'real': real, 'ts': '', 'label': '', 'label_ts': ''}
            if ref['label'] and ref['linked_ts'] >= row['label_ts']:
                row['label'], row['label_ts'] = ref['label'], ref['linked_ts']
            if ts >= row['ts']:
                row.update(ts=ts, session_id=sid, conversation_id=conversation,
                           engine=chat['engine'])

    rows: Dict[str, Dict[str, Any]] = {}
    for key, r in found.items():
        path = Path(r['real'])
        plan = bool(is_plan(r['real']))
        markdown = path.suffix.lower() in ('.md', '.markdown')
        rows[key] = {
            'path': r['real'],
            'filename': path.name,
            'title': r['label'] or (title_for(path) if markdown else path.stem),
            'label': r['label'],
            'kind': 'plan' if plan else 'doc',
            'location': os.path.relpath(r['real'], root) if _inside(r['real'], root) else path.name,
            'task': '',
            'ts': r['ts'],
            'ts_relative': time_ago(r['ts']),
            'session_id': r.get('session_id', ''),
            'conversation_id': r.get('conversation_id', ''),
            'engine': r.get('engine', ''),
            'deletable': plan,
        }
        if worktree_relative(r['real'], root):
            rows[key]['unmerged'] = True
    return rows
