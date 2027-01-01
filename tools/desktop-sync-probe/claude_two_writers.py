"""Two writers on one Claude Code chat, in a throwaway folder.

Models the case the design doc calls "both sides open at once":

  A  a long-lived process holding the chat open, fed over stream-json stdin
     (how a dashboard keeps a chat warm between turns)
  B  a second process that resumes the SAME session id and adds a turn
     (the user going back to the terminal or the desktop app)

Order of turns: seed, A1, B1, A2, then a fresh third process resumes the chat
and is asked which code words it has seen. The transcript tree is printed so a
fork is visible. Only ever run this in a folder made for it.

Usage:
    python claude_two_writers.py <throwaway cwd>
"""
import json
import os
import shutil
import subprocess
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from claude_turn import run_turn  # noqa: E402

WORD = 'Reply with exactly the single word {} and nothing else.'


def clean_env():
    return {k: v for k, v in os.environ.items()
            if not k.startswith('CLAUDE_CODE_') and k != 'CLAUDECODE'}


class LiveChat:
    """Process A: one CLI process kept open across turns."""

    def __init__(self, cwd, session_id):
        argv = [shutil.which('claude') or 'claude', '--print', '--verbose',
                '--input-format', 'stream-json', '--output-format', 'stream-json',
                '--model', 'haiku', '--setting-sources', 'project',
                '--strict-mcp-config', '--resume', session_id]
        self.proc = subprocess.Popen(argv, cwd=cwd, env=clean_env(),
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True,
                                     encoding='utf-8', errors='replace')
        self.stderr = []
        threading.Thread(target=self._drain, daemon=True).start()

    def _drain(self):
        for line in self.proc.stderr:
            self.stderr.append(line.rstrip())

    def turn(self, text):
        msg = {'type': 'user', 'message': {
            'role': 'user', 'content': [{'type': 'text', 'text': text}]}}
        self.proc.stdin.write(json.dumps(msg) + '\n')
        self.proc.stdin.flush()
        for line in self.proc.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get('type') == 'result':
                return {'session_id': ev.get('session_id'),
                        'result': ev.get('result'), 'is_error': ev.get('is_error')}
        return {'error': 'process ended before a result', 'stderr': self.stderr[-5:]}

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=30)
        except Exception as e:
            print(f'close: {e}')
        return self.proc.returncode


def main(cwd):
    seed = run_turn(cwd, WORD.format('SEED'))
    print('seed   ', seed)
    sid = seed['session_id']
    a = LiveChat(cwd, sid)
    print('A pid  ', a.proc.pid)
    print('A1     ', a.turn(WORD.format('APPLE')))
    print('B1     ', run_turn(cwd, WORD.format('BANANA'), resume=sid))
    print('A2     ', a.turn(WORD.format('CHERRY')))
    print('A rc   ', a.close(), a.stderr[-3:])
    print('fresh  ', run_turn(
        cwd, 'List every single code word you were asked to reply with so far in '
             'this conversation, in order, comma separated, nothing else.',
        resume=sid))
    print('session', sid)


if __name__ == '__main__':
    main(sys.argv[1])
