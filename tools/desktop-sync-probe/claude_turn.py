"""One short headless Claude Code turn in a throwaway folder, for the
desktop-conversation-sync probes (docs/DESKTOP_CONVERSATION_SYNC_DESIGN.md).

Usage:
    python claude_turn.py <cwd> <prompt> [--resume <session id>] [--fork]
                          [--name <display name>] [--session-id <uuid>]

Prints the session id the CLI reports, the reply and any stderr. Uses the
cheapest model and skips user settings and MCP servers so the probe leaves as
little behind as possible. Never point it at a folder that holds real chats.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys


def run_turn(cwd, prompt, resume=None, fork=False, name=None, session_id=None,
             model='haiku', timeout=180):
    argv = [shutil.which('claude') or 'claude', '-p', prompt, '--model', model,
            '--setting-sources', 'project', '--strict-mcp-config',
            '--output-format', 'json']
    if resume:
        argv += ['--resume', resume]
    if fork:
        argv += ['--fork-session']
    if name:
        argv += ['--name', name]
    if session_id:
        argv += ['--session-id', session_id]
    env = {k: v for k, v in os.environ.items()
           if not k.startswith('CLAUDE_CODE_') and k != 'CLAUDECODE'}
    proc = subprocess.run(argv, cwd=cwd, env=env, capture_output=True,
                          text=True, timeout=timeout, shell=False,
                          stdin=subprocess.DEVNULL)
    out = {'rc': proc.returncode, 'stderr': proc.stderr.strip()[:600]}
    try:
        data = json.loads(proc.stdout)
        out.update({k: data.get(k) for k in ('session_id', 'result', 'is_error')})
    except ValueError:
        out['stdout'] = proc.stdout.strip()[:600]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cwd')
    ap.add_argument('prompt')
    ap.add_argument('--resume')
    ap.add_argument('--fork', action='store_true')
    ap.add_argument('--name')
    ap.add_argument('--session-id')
    ap.add_argument('--model', default='haiku')
    a = ap.parse_args()
    print(json.dumps(run_turn(a.cwd, a.prompt, a.resume, a.fork, a.name,
                              a.session_id, a.model)))


if __name__ == '__main__':
    sys.exit(main())
