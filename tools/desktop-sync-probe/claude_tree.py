"""Print the message tree of one Claude Code transcript (JSONL) so a fork is
visible: every typed user turn and assistant reply with its uuid, parent and
the process that wrote it. Read-only.

Usage:
    python claude_tree.py <path to session .jsonl>
"""
import json
import sys


def text_of(rec):
    msg = rec.get('message') or {}
    content = msg.get('content')
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if isinstance(block, dict) and block.get('type') == 'text':
            parts.append(block.get('text', ''))
    return ' '.join(parts)


def main(path):
    rows, parents = [], {}
    with open(path, encoding='utf-8', errors='replace') as fh:
        for n, line in enumerate(fh, 1):
            try:
                rec = json.loads(line)
            except ValueError:
                print(f'line {n}: NOT JSON ({len(line)} bytes)')
                continue
            uuid = rec.get('uuid')
            if uuid:
                parents[uuid] = rec.get('parentUuid')
            if rec.get('type') in ('user', 'assistant'):
                txt = text_of(rec).strip().replace('\n', ' ')
                if txt:
                    rows.append((n, rec.get('type'), uuid, rec.get('parentUuid'),
                                 rec.get('sessionId'), txt[:70]))
    children = {}
    for uuid, parent in parents.items():
        children.setdefault(parent, []).append(uuid)
    forks = {p: c for p, c in children.items() if p and len(c) > 1}
    for n, kind, uuid, parent, sid, txt in rows:
        print(f'{n:4} {kind:9} {str(uuid)[:8]} <- {str(parent)[:8]} '
              f'sid={str(sid)[:8]} {txt}')
    leaves = [u for u in parents if u not in children]
    print(f'records with a uuid: {len(parents)}; fork points: {len(forks)}; '
          f'leaves: {len(leaves)}')
    for parent, kids in forks.items():
        print(f'  fork at {parent[:8]} -> {[k[:8] for k in kids]}')


if __name__ == '__main__':
    main(sys.argv[1])
