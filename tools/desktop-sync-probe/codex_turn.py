"""One short headless Codex turn in a throwaway folder, for the
desktop-conversation-sync probes (docs/DESKTOP_CONVERSATION_SYNC_DESIGN.md).

Usage:
    python codex_turn.py <cwd> <prompt> [--resume <thread id>]

Read-only sandbox, low effort. Prints the thread id and the reply. Never point
it at a folder or a thread that holds real work.
"""
import argparse
import json
import shutil
import subprocess
import sys


def run_turn(cwd, prompt, resume=None, timeout=240, extra=None):
    binary = shutil.which('codex') or 'codex'
    if resume:
        argv = [binary, 'exec', 'resume', resume, '--json',
                '-c', 'sandbox_mode="read-only"', '--skip-git-repo-check']
    else:
        argv = [binary, 'exec', '--json', '-s', 'read-only',
                '--skip-git-repo-check']
    argv += ['-c', 'model_reasoning_effort="low"']
    argv += list(extra or [])
    argv.append(prompt)
    proc = subprocess.run(argv, cwd=cwd, capture_output=True, text=True,
                          timeout=timeout, stdin=subprocess.DEVNULL,
                          encoding='utf-8', errors='replace')
    out = {'rc': proc.returncode, 'thread_id': None, 'reply': None,
           'events': [], 'stderr': proc.stderr.strip()[-400:]}
    for line in proc.stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        kind = ev.get('type')
        out['events'].append(kind)
        if kind == 'thread.started':
            out['thread_id'] = ev.get('thread_id')
        item = ev.get('item') or {}
        if kind == 'item.completed' and item.get('type') == 'agent_message':
            out['reply'] = item.get('text')
        if kind in ('error', 'turn.failed'):
            out['error'] = json.dumps(ev)[:400]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cwd')
    ap.add_argument('prompt')
    ap.add_argument('--resume')
    a = ap.parse_args()
    print(json.dumps(run_turn(a.cwd, a.prompt, a.resume)))


if __name__ == '__main__':
    sys.exit(main())
