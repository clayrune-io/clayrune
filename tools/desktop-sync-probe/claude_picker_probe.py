"""Drive the interactive Claude Code terminal UI inside a pseudo-terminal, for
the desktop-conversation-sync probes (docs/DESKTOP_CONVERSATION_SYNC_DESIGN.md).

The question it answers: which chats does the terminal's own resume list show?
A chat started in the terminal, the same chat after a headless `-p --resume`
turn (what Clayrune sends), and a chat that was started headless.

Usage:
    python claude_picker_probe.py chat   <cwd> <prompt> [<session id>]
                                          # one interactive turn, new or resumed
    python claude_picker_probe.py picker <cwd>            # open the resume list

Windows only (needs pywinpty). It starts its own `claude` process and stops
only that process. Never point it at a folder that holds real chats.
"""
import os
import re
import shutil
import sys
import threading
import time

from winpty import PtyProcess

ANSI = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b[()][A-Z0-9]|\x1b[=>]')
FLAGS = ['--model', 'haiku', '--setting-sources', 'project', '--strict-mcp-config']


class Screen:
    def __init__(self, argv, cwd):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith('CLAUDE_CODE_') and k != 'CLAUDECODE'}
        self.proc = PtyProcess.spawn(argv, cwd=cwd, env=env, dimensions=(45, 150))
        self.buf = []
        self.lock = threading.Lock()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        while True:
            try:
                chunk = self.proc.read(4096)
            except Exception:
                return
            if not chunk:
                return
            with self.lock:
                self.buf.append(chunk)

    def text(self):
        with self.lock:
            raw = ''.join(self.buf)
        return ANSI.sub('', raw).replace('\r', '\n')

    def wait_for(self, pattern, timeout):
        end = time.time() + timeout
        while time.time() < end:
            if re.search(pattern, self.text(), re.I):
                return True
            time.sleep(0.4)
        return False

    def send(self, keys):
        self.proc.write(keys)

    def close(self):
        for keys in ('\x1b', '\x03', '\x03'):
            try:
                self.send(keys)
                time.sleep(0.6)
            except Exception:
                break
        if self.proc.isalive():
            self.proc.terminate(force=True)   # our own child, by handle


def tail(text, lines=45):
    rows = [r.rstrip() for r in text.split('\n') if r.strip()]
    return '\n'.join(rows[-lines:])


def accept_trust(scr):
    # The dialog's default row is "No, exit": move down one row, then confirm.
    if scr.wait_for(r'Trust this folder', 12):
        scr.send('\x1b[B')
        time.sleep(0.8)
        scr.send('\r')
        time.sleep(3)
        return True
    return False


def main():
    mode, cwd = sys.argv[1], sys.argv[2]
    exe = shutil.which('claude') or 'claude'
    if mode == 'chat':
        prompt = sys.argv[3]
        resume = ['--resume', sys.argv[4]] if len(sys.argv) > 4 else []
        scr = Screen([exe] + resume + FLAGS, cwd)
        print('trust dialog seen:', accept_trust(scr))
        time.sleep(4)
        scr.send(prompt)
        time.sleep(1)
        scr.send('\r')
        marker = re.search(r'word (\w+)', prompt)
        seen = scr.wait_for(r'●\s*' + marker.group(1) if marker else r'●', 90)
        print('reply seen:', seen)
        time.sleep(2)
        scr.send('/exit')
        time.sleep(1)
        scr.send('\r')
        time.sleep(4)
        print(tail(scr.text(), 30))
        scr.close()
    elif mode == 'picker':
        scr = Screen([exe, '--resume'] + FLAGS, cwd)
        print('trust dialog seen:', accept_trust(scr))
        time.sleep(8)
        print(tail(scr.text(), 45))
        scr.close()
    else:
        sys.exit('mode must be chat or picker')


if __name__ == '__main__':
    main()
