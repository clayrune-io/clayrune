"""Import files and diagrams presented in a project's earlier Claude and Codex chats."""
from __future__ import annotations

import hashlib
import os
import re
import stat
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import unquote

from mc import agent_runtime as runtime, claude_paths, documents_presented, media
from mc.core import _log
from mc.harness_text import strip_system_reminders
from mc.media_path_safety import has_network_or_device_prefix, is_secret_file
from mc.project_record_path import is_plain_project_id

MAX_FILE_BYTES = 256 * 1024**2
MAX_TOTAL_BYTES = 1024**3

_KINDS = {
    'image': 'png jpg jpeg gif webp bmp svg ico tif tiff avif',
    'video': 'mp4 mov webm m4v',
    'audio': 'mp3 wav ogg oga opus m4a aac flac',
    'model': 'stl 3mf step stp obj glb gltf',
    'document': 'pdf',
    'page': 'html htm',
    'archive': 'zip',
    'firmware': 'uf2',
}
_KIND_BY_EXT = {ext: kind for kind, exts in _KINDS.items() for ext in exts.split()}
_EXT = r'\.(?:' + '|'.join(sorted(_KIND_BY_EXT, key=len, reverse=True)) + ')'
_END = _EXT + r'(?::\d+(?::\d+)?)?'
_START = r'(?:[A-Z]:[\\/]|/|\\\\)'
_MD = re.compile(r'\[[^\]\n]*\]\(\s*(?:<([^>\r\n]+)>|((?:[^()\r\n]|\([^()\r\n]*\))+?))\s*\)')
_QUOTED = re.compile(r'([`"])(.*?)\1')
_BARE = re.compile(r'(?<![\w:/\\%.])(' + _START
                   + r'(?:(?![ \t]+' + _START + r')[^\r\n`"<>|])*?' + _END
                   + r')(?![\w:/\\-]|\.\w)', re.I)
_FILE_END = re.compile(_END + r'$', re.I)
_MAYBE = re.compile(_EXT + r'\b|%[0-9a-f]{2}|[`]{3}mermaid', re.I)
_CODE_FENCE = re.compile(r'^[ \t]*([`]{3,}|~{3,})[^\r\n]*\r?\n.*?^[ \t]*\1[ \t]*\r?$', re.S | re.M)
_THREAD_ID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', re.I)
_LINE_NUMBER = re.compile(r':\d+(?::\d+)?$')


def _refs(text: str) -> Iterator[str]:
    """Take delimited links first so a space or a parenthesis can belong to the path."""
    paths: dict[str, None] = {}

    def take(raw: str) -> None:
        path = _LINE_NUMBER.sub('', unquote(raw.strip().strip('`"<>')))
        if re.match(_START, path, re.I) and _FILE_END.search(path):
            paths[path] = None

    def take_marker(match: re.Match[str]) -> str:
        take(match[1])
        return ' '

    def take_link(match: re.Match[str]) -> str:
        target = match[1] or match[2]
        # Optional Markdown title, after a bare target.
        target = re.sub(r'''\s+["'][^"']*["']$''', '', target)
        take(target)
        return ' '

    def take_quoted(match: re.Match[str]) -> str:
        take(match[2])
        return ' '

    rest = documents_presented._MARKER_RE.sub(take_marker, text)
    rest = _MD.sub(take_link, rest)
    rest = _QUOTED.sub(take_quoted, rest)
    for match in _BARE.finditer(rest):
        take(match[1])
    yield from paths


def _local_path(raw: str) -> Path | None:
    value = raw
    if os.name == 'nt' and re.match(r'^/[A-Z]:[/\\]', value, re.I):
        value = value[1:]
    if has_network_or_device_prefix(value) or '\x00' in value:
        return None
    if os.name == 'nt':
        value = value.removeprefix('\\\\?\\').removeprefix('//?/')
    path = Path(value)
    # Windows alternate data streams and device aliases aren't regular files.
    if not path.is_absolute() or (os.name == 'nt' and (
        any(':' in part for part in path.parts[1:]) or path.is_reserved()
    )):
        return None
    return path


def _inside(path: Path, root: Path) -> bool:
    return path != root and path.is_relative_to(root)


def _source_root(raw: str) -> Path | None:
    path = _local_path(raw)
    if path is None:
        return None
    try:
        real = path.resolve(strict=True)
        if (len(real.parts) >= 3 and not has_network_or_device_prefix(str(real))
                and not Path.home().resolve().is_relative_to(real) and real.is_dir()):
            return real
    except (OSError, RuntimeError, ValueError):
        return None
    return None


def _timestamp(value: object) -> float:
    if not isinstance(value, str):
        return 0
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
    except (OSError, OverflowError, ValueError):
        return 0


@dataclass(frozen=True)
class Reference:
    row: dict
    size: int = 0
    path: Path | None = None


@dataclass
class Collection:
    project: Path
    refs: dict[tuple, Reference] = field(default_factory=dict)
    skipped: Counter[str] = field(default_factory=Counter)
    chats: Counter[str] = field(default_factory=Counter)

    def _keep(self, key: tuple, ref: Reference) -> None:
        previous = self.refs.get(key)
        if previous is None or previous.row['ts'] < ref.row['ts']:
            self.refs[key] = ref

    def file(self, raw: str, roots: set[Path], thread: str, ts: float | None) -> None:
        path = _local_path(raw)
        if path is None:
            self.skipped['unsafe_path'] += 1
            return
        if is_secret_file(str(path)):
            self.skipped['secret_file'] += 1
            return
        try:
            # Test containment after resolving symlinks and directory junctions.
            # Nonexistent paths can still be classified as outside the chat.
            real = path.resolve()
            if has_network_or_device_prefix(str(real)) or not any(_inside(real, root) for root in roots):
                self.skipped['outside_chat'] += 1
                return
            if is_secret_file(str(real)):
                self.skipped['secret_file'] += 1
                return
            kind = _KIND_BY_EXT.get(real.suffix.lower().lstrip('.'))
            info = real.stat()
        except FileNotFoundError:
            self.skipped['missing_file'] += 1
            return
        except (OSError, RuntimeError, ValueError):
            self.skipped['unreadable_file'] += 1
            return
        if kind is None or not stat.S_ISREG(info.st_mode):
            self.skipped['unsupported_file'] += 1
            return
        # The limits are for copies. A file in the project folder stays where it is.
        if info.st_size > MAX_FILE_BYTES and not _inside(real, self.project):
            self.skipped['file_too_large'] += 1
            return
        self._keep(('file', real), Reference({
            'kind': kind, 'path': str(real), 'session_id': thread,
            'ts': info.st_mtime if ts is None else ts,
        }, info.st_size, real))

    def reply(self, text: str, roots: set[Path], thread: str, ts: float) -> None:
        text = strip_system_reminders(text)
        for source in media._MERMAID_RE.findall(text):
            source = source.strip()
            if source:
                self._keep(('diagram', source), Reference({
                    'kind': 'diagram', 'source': source, 'session_id': thread, 'ts': ts,
                }))
        plain = _CODE_FENCE.sub('', media._MERMAID_RE.sub('', text))
        for path in _refs(plain):
            self.file(path, roots, thread, ts)


def _claude_chats(project: Path) -> Iterator[tuple[Path, Callable[[Collection], None]]]:
    seen: set[str] = set()
    for name in claude_paths.dir_names(str(project)):
        home = runtime._CLAUDE_HOME
        for folder, worktree in [(home / name, False),
                                 *((p, True) for p in home.glob(f'{name}--clayrune-agents-*'))]:
            for path in folder.glob('*.jsonl'):
                if path.name not in seen and not runtime.is_transcript_incognito(path.stem):
                    seen.add(path.name)
                    yield path, partial(_claude_replies, path=path, worktree=worktree)


def _claude_replies(scan: Collection, path: Path, worktree: bool) -> None:
    root_cache: dict[str, Path | None] = {}
    worktrees = scan.project / '.clayrune' / 'agents'
    with path.open(encoding='utf-8', errors='replace') as handle:
        for line in handle:
            if '"assistant"' not in line or not _MAYBE.search(line):
                continue
            obj = documents_presented.ChatCollector._load(line)
            if not obj or obj.get('type') != 'assistant' or obj.get('isSidechain') or obj.get('isMeta'):
                continue
            cwd = obj.get('cwd')
            if isinstance(cwd, str):
                if cwd not in root_cache:
                    root_cache[cwd] = _source_root(cwd)
                root = root_cache[cwd]
            else:
                root = None if worktree else scan.project
            if root is None or not (root == scan.project or (worktree and _inside(root, worktrees))):
                continue
            message = obj.get('message')
            if isinstance(message, dict):
                text = documents_presented._join(message.get('content'), 'text')
                scan.reply(text, {root}, path.stem, _timestamp(obj.get('timestamp')))


def _codex_chats(project: Path) -> Iterator[tuple[Path, Callable[[Collection], None]]]:
    # Also include chats archived by the Codex app. If a thread is in both
    # directories, use the active rollout.
    archived = runtime._CODEX_HOME.parent / 'archived_sessions'
    seen: set[str] = set()
    for path in [*runtime._codex_rollout_files(), *archived.glob('rollout-*.jsonl'),
                 *archived.glob('rollout-*.jsonl.zst')]:
        cwd, thread = runtime._codex_read_meta(path)
        if (not thread or not _THREAD_ID.fullmatch(thread) or thread in seen
                or runtime.is_transcript_incognito(thread)):
            continue
        local_cwd = cwd if cwd and _local_path(cwd) is not None else None
        if runtime.codex_chat_in_project(local_cwd, thread, str(project), rollout=path):
            seen.add(thread)
            yield path, partial(_codex_replies, path=path, cwd=local_cwd or '', thread=thread)


def _codex_replies(scan: Collection, path: Path, cwd: str, thread: str) -> None:
    roots: set[Path] = set()
    tried: set[str] = set()

    def add_root(raw: object) -> None:
        if isinstance(raw, str) and raw not in tried:
            tried.add(raw)
            if (root := _source_root(raw)) is not None:
                roots.add(root)

    add_root(cwd)
    generated = runtime._CODEX_HOME.parent.resolve() / 'generated_images' / thread
    if _source_root(str(generated)) == generated:
        roots.add(generated)

    with runtime.open_codex_rollout(path) as handle:
        for line in handle:
            if '"turn_context"' not in line and ('"assistant"' not in line or not _MAYBE.search(line)):
                continue
            obj = documents_presented.ChatCollector._load(line)
            payload = obj.get('payload') if obj else None
            if not obj or not isinstance(payload, dict):
                continue
            if obj.get('type') == 'turn_context':
                add_root(payload.get('cwd'))
            elif (obj.get('type') == 'response_item' and payload.get('type') == 'message'
                  and payload.get('role') == 'assistant'):
                text = documents_presented._join(payload.get('content'), 'output_text')
                scan.reply(text, roots, thread, _timestamp(obj.get('timestamp')))

    if generated in roots:
        for image in generated.iterdir():
            if _KIND_BY_EXT.get(image.suffix.lower().lstrip('.')) == 'image':
                # Prefer a reply's date when the reply named the image.
                if ('file', image) not in scan.refs:
                    scan.file(str(image), {generated}, thread, None)


def collect(project_path: str, cancelled: Callable[[], bool] = lambda: False) -> Collection:
    """Read history without writing any files."""
    project = _source_root(project_path)
    if project is None:
        raise ValueError('Choose a project with a local folder.')
    scan = Collection(project)
    for engine, chats in (('claude', _claude_chats(project)), ('codex', _codex_chats(project))):
        for path, read in chats:
            if cancelled():
                return scan
            try:
                read(scan)
                scan.chats[engine] += 1
            except Exception as exc:  # includes decoder-specific errors in compressed rollouts
                _log(f'[media-import] could not read {engine} chat {path.name}: {exc}', flush=True)
                scan.skipped['unreadable_chat'] += 1
    return scan


def _copy(ref: Reference, source: Path, destination: Path) -> None:
    # Refuse preexisting junctions, symlinks and redirected destination parents.
    if destination.resolve() != destination or destination.is_symlink():
        raise OSError('redirected media destination')
    if destination.is_file():
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.parent.resolve(strict=True) != destination.parent or source.resolve(strict=True) != source:
        raise OSError('redirected media path')
    temp = NamedTemporaryFile(dir=destination.parent, delete=False)
    pending = Path(temp.name)
    try:
        with temp, source.open('rb') as original:
            remaining = ref.size
            while remaining:
                chunk = original.read(min(remaining, 1024**2))
                if not chunk:
                    raise OSError('media changed while it was being copied')
                temp.write(chunk)
                remaining -= len(chunk)
            if original.read(1):
                raise OSError('media grew while it was being copied')
        pending.replace(destination)
    finally:
        pending.unlink(missing_ok=True)


def prepare(scan: Collection, project_id: str, media_dir: Path,
            cancelled: Callable[[], bool] = lambda: False) -> list[dict]:
    """Prepare gallery rows, copying external files into this install's media store."""
    if not is_plain_project_id(project_id):
        raise ValueError('Invalid project ID.')
    root = media_dir.resolve() / 'imported' / project_id
    rows: list[dict] = []
    total = 0
    for ref in sorted(scan.refs.values(), key=lambda item: item.row['ts'], reverse=True):
        if cancelled():
            break
        row = dict(ref.row)
        if ref.path is not None and not _inside(ref.path, scan.project):
            if ref.size + total > MAX_TOTAL_BYTES:
                scan.skipped['total_size_limit'] += 1
                continue
            identity = hashlib.sha256(os.fsencode(os.path.normcase(ref.path))).hexdigest()
            destination = root / identity / ref.path.name
            try:
                _copy(ref, ref.path, destination)
            except (OSError, RuntimeError, ValueError) as exc:
                _log(f'[media-import] could not copy a file for {project_id}: {exc}', flush=True)
                scan.skipped['copy_failed'] += 1
                continue
            row['path'] = str(destination)
            total += ref.size
        rows.append(row)
    return rows
