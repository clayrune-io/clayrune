"""Writer and reader for the list of children a rollover is waiting on."""

import re
from collections.abc import Mapping, Sequence

TASK_LIMIT = 200
_HEADER = ('=== Still waiting on {count} dispatched session(s) '
           '— do not re-dispatch these, they will notify back when done ===')
_FOOTER = '=== End of dispatched sessions ==='
_START = re.compile(re.escape(_HEADER).replace(r'\{count\}', r'(\d+)') + r'\r?\n')
_ROW = re.compile(r'^- [\w.-]* \([\w-]+\): ?', re.MULTILINE)
_LINE_END = re.compile(r'\r?\n')
_PARAGRAPH = re.compile(r'\r?\n[ \t]*\r?\n')
# These are the only generated sections which followed the old waiting list.
# A generic === heading is legal inside both a task and a person's message.
_NEXT_BLOCK = re.compile(
    r'\r?\n\r?\n(?=\s*(?:'
    r'=== Mid-task rollover state ===\r?\n[\s\S]*?'
    r'^=== End of mid-task rollover state ===[ \t]*\r?$'
    r'|=== Still running: \d+ background job\(s\) this chat started ===\r?\n- job ))',
    re.MULTILINE,
)


def render(children: Sequence[Mapping[str, str]]) -> str:
    rows = [f"- {child['session_id']} ({child['status']}): "
            + ' '.join(child['task'].split()) for child in children]
    return '\n'.join([_HEADER.format(count=len(rows)), *rows, _FOOTER])


def strip_leading(text: str) -> str:
    header = _START.match(text)
    if header is None:
        return text
    count = int(header[1])
    row_start = header.end()
    for _ in range(count):
        row = _ROW.match(text, row_start)
        if row is None:
            break
        line_end = _LINE_END.search(text, row.end())
        row_start = line_end.end() if line_end else len(text)
    else:
        if text.startswith(_FOOTER, row_start):
            end = row_start + len(_FOOTER)
            if end == len(text) or _LINE_END.match(text, end):
                return text[end:]

    # Legacy tasks were copied verbatim and capped at TASK_LIMIT. Find the
    # declared rows within that budget, including any blank lines in a task.
    row = _ROW.match(text, header.end())
    if row is None:
        return text
    for _ in range(count - 1):
        next_row = _ROW.search(text, row.end())
        if (next_row is None
                or len(text[row.end():next_row.start()].replace('\r\n', '\n')) > TASK_LIMIT + 1):
            break
        row = next_row

    if boundary := _NEXT_BLOCK.search(text, row.end()):
        if len(text[row.end():boundary.start()].replace('\r\n', '\n')) <= TASK_LIMIT:
            return text[boundary.end():]

    # Without an identifiable following section, the first blank line after
    # the final row is the only user boundary the old writer provided. Leave
    # everything beyond that boundary visible.
    if paragraph := _PARAGRAPH.search(text, row.end()):
        if len(text[row.end():paragraph.start()].replace('\r\n', '\n')) <= TASK_LIMIT:
            return text[paragraph.end():]
    if len(text[row.end():].replace('\r\n', '\n')) <= TASK_LIMIT:
        return ''
    return text[row.end():]
