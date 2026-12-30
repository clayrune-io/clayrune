"""One plain line for what a working agent is doing, from its latest tool call.

Shows the agent's own description or a file name, never the command it ran.
"""
from __future__ import annotations

from pathlib import PurePosixPath

_LIMIT = 120
_FILE = {'Read': 'Reading', 'Edit': 'Editing', 'Write': 'Writing', 'NotebookEdit': 'Editing'}
_PLAIN = {'Grep': 'Searching the files', 'Glob': 'Looking for files', 'WebSearch': 'Searching the web',
          'WebFetch': 'Reading a web page', 'ToolSearch': 'Finding a tool', 'Skill': 'Loading a skill',
          'Bash': 'Running a command', 'PowerShell': 'Running a command', 'Agent': 'Asking a helper',
          'Task': 'Asking a helper'}
CODEX_STEP = 'Running a command'


def claude_step(blocks) -> str:
    """The last tool call in one assistant message; '' when it has none."""
    for block in reversed(blocks if isinstance(blocks, list) else []):
        if not isinstance(block, dict) or block.get('type') != 'tool_use':
            continue
        name = str(block.get('name') or '')
        given = block.get('input') if isinstance(block.get('input'), dict) else {}
        path = given.get('file_path') or given.get('notebook_path')
        if name in _FILE and isinstance(path, str) and path:
            line = f'{_FILE[name]} {PurePosixPath(path.replace(chr(92), "/")).name}'
        else:
            described = given.get('description') if name in _PLAIN else ''
            line = described if isinstance(described, str) and described.strip() else _PLAIN.get(name, 'Using a tool')
        line = ' '.join(line.split())
        return line if len(line) <= _LIMIT else line[:_LIMIT - 1].rstrip() + '…'
    return ''
