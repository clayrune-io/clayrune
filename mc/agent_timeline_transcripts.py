"""Incremental projection of vendor transcripts onto visible timeline turns."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import json
from pathlib import Path
import re

from mc import agent_runtime as runtime
from mc.agent_mail_conversation_line import _MACHINE_PREFIXES
from mc.agent_timeline_step import CODEX_STEP, claude_step
from mc.harness_text import strip_system_reminders
from mc.midturn_rollover import ROLL_MESSAGE, _BLOCK_END, _BLOCK_START, carried_user_text
from mc.project_ledger import epoch

_NOTICE = re.compile(
    r'^\[(?:dispatched agent finished|background job (?:finished|complete[d]?)|job (?:finished|completed)'
    r'|server (?:restarted|restart)|scheduled run|backlog run|steward cycle|night.review)\b', re.I)
_SYSTEM = ('<environment_context', '<user_instructions', '<permissions instructions',
           '<task-notification', '<system-reminder', 'This session is being continued',
           'Caveat: The messages below', 'Stop hook feedback:')
_CARRIED_STAMP = re.compile(r'(?m)^- \[(\d\d):(\d\d):(\d\d)Z\] ')


def cleaned(text: str, provider: str = 'claude', *, clipped: bool = False) -> str:
    if provider == 'codex':
        text = runtime._strip_codex_system_prefix(text)
    text = runtime.strip_injected_preamble(text, clipped=clipped)
    if runtime.is_nonuser_message(text):
        return ''
    return strip_system_reminders(text).strip()


# "From Dave (some_project session 4ad1d0337775), 2026-12-30." opens a message one
# agent sends another. JavaScript twin: static/js/chat-sender-line.js.
_SENDER = re.compile(r'From [^(\n]{1,40} \([^)\n]{0,80}\bsession [^)\n]{1,40}\)(?:,? \d{4}-\d{2}-\d{2})?[.,:]?\s+(?=\S)')


def without_sender(text: str) -> str:
    """The text a title should start from."""
    return _SENDER.sub('', text, count=1) if _SENDER.match(text) else text


def hidden(text: str) -> bool:
    return bool(_NOTICE.match(text) or runtime.is_callback_notice(text)
                or text.startswith(_SYSTEM) or text.lower().startswith(_MACHINE_PREFIXES))


def parts(content, kinds: tuple[str, ...]) -> str:
    if isinstance(content, str):
        return content.strip()
    return '\n'.join(str(block.get('text') or '').strip() for block in content or []
                     if isinstance(block, dict) and block.get('type') in kinds).strip()


@dataclass(frozen=True)
class Turn:
    key: str
    time: float
    text: str
    role: str
    handoff: bool = False
    carried: bool = False


@dataclass
class Transcript:
    stamp: tuple[int, int, int] = (0, 0, 0)
    offset: int = 0
    turns: list[Turn] = field(default_factory=list)
    title: str = ''
    pending: list[Turn] = field(default_factory=list)
    pending_message: str = ''
    final: bool = False
    opened: bool = False
    predecessor: tuple[str, str] | None = None
    step: str = ''
    note: str = ''  # what the agent last said mid-turn; never a reply of its own

    def finish(self, legacy: bool = False):
        if self.pending and (self.final or legacy):
            self.turns.append(self.reply())
        self.pending.clear()
        self.pending_message = ''
        self.final = False

    def remark(self, text: str = ''):
        """Text that turned out to lead into more work is progress, not a reply."""
        text = text or '\n\n'.join(turn.text for turn in self.pending)
        if text and not hidden(text):
            self.note = text

    def reply(self) -> Turn:
        last = self.pending[-1]
        return Turn(self.pending[0].key, last.time, '\n\n'.join(t.text for t in self.pending), 'agent')

    def prompt(self, key: str, at: float, raw: str, provider: str):
        self.step = self.note = ''
        lineage = runtime.handoff_lineage(raw)
        if not self.opened:
            self.opened = True
            if lineage and lineage[1]:
                self.predecessor = lineage[0], lineage[1]
        # A rollover can be the only transcript to contain a queued message.
        # Read the existing state frame, retaining each carried message's time.
        frame = raw.rpartition(_BLOCK_START)
        carried = (carried_user_text(frame[1] + frame[2])
                   if not self.turns and frame[1] and ROLL_MESSAGE in frame[2].partition(_BLOCK_END)[2] else '')
        if carried:
            first, _, queued = carried.partition('[sent while that turn was running]\n')
            first = cleaned(first, provider)
            if first and not hidden(first):
                self.turns.append(Turn(key + ':carried', at, first, 'prompt', carried=True))
            stamps = list(_CARRIED_STAMP.finditer(queued))
            for index, stamp in enumerate(stamps):
                end = stamps[index + 1].start() if index + 1 < len(stamps) else len(queued)
                text = cleaned(queued[stamp.end():end], provider)
                if text and not hidden(text):
                    hours, minutes, seconds = map(int, stamp.groups())
                    sent = at - at % 86400 + hours * 3600 + minutes * 60 + seconds
                    self.turns.append(Turn(f'{key}:queued:{index}', sent if sent <= at else sent - 86400,
                                           text, 'prompt', carried=True))
        text = cleaned(raw, provider)
        if text and not hidden(text):
            self.turns.append(Turn(key, at, text, 'prompt', bool(lineage)))

    def visible(self, closed: bool) -> list[Turn]:
        if self.pending and (self.final or closed):
            return [*self.turns, self.reply()]
        return self.turns

    def claude(self, row: dict, fallback: str):
        kind = row.get('type')
        if row.get('isSidechain'):
            return
        if kind == 'custom-title':
            self.title = str(row.get('customTitle') or '')
            return
        at = epoch(row.get('timestamp'))
        key = str(row.get('uuid') or fallback)
        if kind == 'attachment':
            # A message that reached a working chat mid-turn has no user row.
            queued = row.get('attachment')
            if (isinstance(queued, dict) and queued.get('type') == 'queued_command' and at
                    and queued.get('commandMode') == 'prompt' and not queued.get('isMeta')):
                raw = parts(queued.get('prompt'), ('text',))
                if raw:
                    self.finish()
                    self.prompt(key, at, raw, 'claude')
            return
        message = row.get('message') or {}
        if not isinstance(message, dict):
            return
        content = message.get('content')
        if kind == 'user':
            if runtime.is_stop_hook_feedback(row):
                if runtime.stop_hook_kind(row) == 'length':
                    self.pending.clear()
                return
            raw = parts(content, ('text',))
            if not raw or not at:
                return
            self.finish(legacy=True)
            if row.get('isMeta') or row.get('isSynthetic'):
                return
            self.prompt(key, at, raw, 'claude')
        elif kind == 'assistant':
            if row.get('isApiErrorMessage') or row.get('madeBy') in ('synthetic', 'harness'):
                return
            reason = message.get('stop_reason')
            blocks = content if isinstance(content, list) else []
            message_id = str(message.get('id') or key)
            if self.pending_message != message_id:
                self.finish()
            if reason in ('tool_use', 'pause_turn', 'refusal') or any(
                    isinstance(block, dict) and block.get('type') == 'tool_use' for block in blocks):
                if reason != 'refusal':
                    self.remark(parts(content, ('text',)))
                self.pending.clear()
                self.pending_message = message_id
                self.step = claude_step(blocks) or self.step
                return
            text = parts(content, ('text',))
            if text and at:
                self.pending_message = message_id
                self.pending.append(Turn(key, at, text, 'agent'))
                self.final = reason in ('end_turn', 'stop_sequence', 'max_tokens')
        elif kind == 'system' and row.get('subtype') in ('turn_duration', 'stop_hook_summary'):
            if row.get('preventedContinuation'):
                return
            self.finish(legacy=True)

    def codex(self, row: dict, key: str):
        payload = row.get('payload') or {}
        if not isinstance(payload, dict):
            return
        at = epoch(row.get('timestamp'))
        if row.get('type') == 'event_msg' and payload.get('type') in ('task_complete', 'turn_aborted'):
            self.finish(legacy=payload['type'] == 'task_complete')
        if row.get('type') != 'response_item':
            return
        kind, role = payload.get('type'), payload.get('role')
        if kind in ('function_call', 'custom_tool_call', 'local_shell_call'):
            self.remark()
            self.pending.clear()
            self.step = CODEX_STEP
            return
        if kind != 'message' or not at:
            return
        raw = parts(payload.get('content'), ('input_text', 'output_text'))
        if role == 'user':
            self.finish(legacy=True)
            self.prompt(key, at, raw, 'codex')
        elif role == 'assistant' and raw and payload.get('phase') in (None, 'final_answer'):
            self.pending = [Turn(key, at, raw, 'agent')]
            self.final = payload.get('phase') == 'final_answer'
        elif role == 'assistant' and raw:
            self.remark(raw)


class TranscriptCache:
    def __init__(self):
        self.files: OrderedDict[Path, Transcript] = OrderedDict()

    def read(self, path: Path, provider: str) -> Transcript:
        info = path.stat()
        stamp = info.st_ino, info.st_size, info.st_mtime_ns
        cached = self.files.get(path)
        if cached is not None and cached.stamp == stamp:
            self.files.move_to_end(path)
            return cached
        compressed = path.suffix == '.zst'
        append = (cached is not None and stamp[0] == cached.stamp[0]
                  and stamp[1] > cached.stamp[1] and not compressed)
        # Build against a snapshot. An interrupted read can be retried from the
        # previous complete record without publishing a partly mutated parser.
        transcript = Transcript(offset=cached.offset, turns=list(cached.turns), title=cached.title,
                                pending=list(cached.pending), pending_message=cached.pending_message,
                                final=cached.final, opened=cached.opened,
                                predecessor=cached.predecessor, step=cached.step, note=cached.note) if append and cached is not None else Transcript()
        parse = transcript.codex if provider == 'codex' else transcript.claude
        with (runtime.open_codex_rollout(path) if compressed else path.open('rb')) as stream:
            if transcript.offset:
                stream.seek(transcript.offset)
            for line in stream:
                if isinstance(line, bytes):
                    if not line.endswith(b'\n'):
                        break
                    raw = line.decode('utf-8', errors='replace')
                    size = len(line)
                else:
                    raw, size = line, len(line.encode())
                key = f'{path.name}:{transcript.offset}'
                transcript.offset += size
                if not any(token in raw for token in (
                        '"user"', '"assistant"', '"queued_command"', '"custom-title"', '"turn_duration"', '"stop_hook_summary"', '"task_complete"',
                        '"turn_aborted"', '"function_call"', '"custom_tool_call"', '"local_shell_call"')):
                    continue
                try:
                    row = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    parse(row, key)
        transcript.stamp = stamp
        self.files[path] = transcript
        self.files.move_to_end(path)
        if len(self.files) > 1024:
            self.files.popitem(last=False)
        return transcript
