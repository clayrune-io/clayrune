"""Two writers on one Codex chat, in a throwaway folder.

  A  a `codex app-server` process that keeps the thread loaded, the same
     interface the Codex desktop app and IDE extension drive
  B  `codex exec resume <thread id>`, how a dashboard adds a turn today

Order of turns: seed, A:APPLE, B:BANANA, A:CHERRY, then a fresh exec resume is
asked which code words it has seen. Also prints what A's server believes the
thread holds and every notification A received while B was writing.

Usage:
    python codex_two_writers.py <throwaway cwd>
"""
import json
import os
import queue
import shutil
import subprocess
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from codex_turn import run_turn  # noqa: E402

WORD = 'Reply with exactly the single word {} and nothing else.'


class AppServer:
    def __init__(self, cwd):
        self.proc = subprocess.Popen(
            [shutil.which('codex') or 'codex', 'app-server'], cwd=cwd,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8', errors='replace')
        self.inbox = queue.Queue()
        self.next_id = 0
        self.notes = []
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()

    def _read(self):
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            try:
                self.inbox.put(json.loads(line))
            except ValueError:
                pass
        self.inbox.put(None)

    def _drain(self):
        assert self.proc.stderr is not None
        for _ in self.proc.stderr:
            pass

    def _send(self, obj):
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(obj) + '\n')
        self.proc.stdin.flush()

    def notify(self, method, params=None):
        self._send({'method': method, 'params': params or {}})

    def request(self, method, params, timeout=120):
        self.next_id += 1
        rid = self.next_id
        self._send({'id': rid, 'method': method, 'params': params})
        while True:
            msg = self.inbox.get(timeout=timeout)
            if msg is None:
                return {'error': 'server closed'}
            if msg.get('id') == rid and 'method' not in msg:
                return msg.get('result', msg.get('error'))
            self._note(msg)

    def _note(self, msg):
        if 'method' in msg and 'id' in msg:
            # A server-to-client request (an approval). Decline: the probe
            # never approves anything.
            self._send({'id': msg['id'], 'result': {'decision': 'denied'}})
        self.notes.append(msg)

    def wait_turn(self, timeout=240):
        reply = None
        while True:
            msg = self.inbox.get(timeout=timeout)
            if msg is None:
                return {'error': 'server closed', 'reply': reply}
            self._note(msg)
            method = msg.get('method')
            params = msg.get('params') or {}
            item = params.get('item') or {}
            if method == 'item/completed' and item.get('type') == 'agentMessage':
                reply = item.get('text')
            if method == 'turn/completed':
                turn = params.get('turn') or {}
                return {'reply': reply, 'status': turn.get('status'),
                        'error': turn.get('error')}

    def drain_notes(self):
        while True:
            try:
                msg = self.inbox.get_nowait()
            except queue.Empty:
                break
            if msg is not None:
                self._note(msg)
        methods = [n.get('method') for n in self.notes]
        self.notes = []
        return methods

    def close(self):
        try:
            assert self.proc.stdin is not None
            self.proc.stdin.close()
            self.proc.wait(timeout=30)
        except Exception as e:
            print(f'close: {e}')
            self.proc.terminate()
        return self.proc.returncode


def user_words(read_result):
    words = []
    thread = (read_result or {}).get('thread') or {}
    for turn in thread.get('turns') or []:
        for item in turn.get('items') or []:
            if item.get('type') == 'agentMessage':
                words.append(item.get('text'))
    return words


def main(cwd):
    seed = run_turn(cwd, WORD.format('SEED'))
    tid = seed['thread_id']
    print('seed    ', tid, seed['reply'])
    a = AppServer(cwd)
    print('A pid   ', a.proc.pid)
    init = a.request('initialize', {'clientInfo': {
        'name': 'desktop-sync-probe', 'title': 'Desktop sync probe',
        'version': '0.0.1'}})
    print('A init  ', json.dumps(init)[:160])
    a.notify('initialized')
    res = a.request('thread/resume', {'threadId': tid, 'sandbox': 'read-only',
                                      'approvalPolicy': 'never'})
    print('A resume', 'error' if 'thread' not in (res or {}) else 'ok',
          json.dumps(res)[:200] if 'thread' not in (res or {}) else '')
    a.request('turn/start', {'threadId': tid, 'effort': 'low', 'input': [
        {'type': 'text', 'text': WORD.format('APPLE')}]})
    print('A1      ', a.wait_turn())
    a.drain_notes()
    b = run_turn(cwd, WORD.format('BANANA'), resume=tid)
    print('B1      ', b['rc'], b['reply'], b.get('error'))
    print('A heard while B wrote:', a.drain_notes())
    a.request('turn/start', {'threadId': tid, 'effort': 'low', 'input': [
        {'type': 'text', 'text': WORD.format('CHERRY')}]})
    print('A2      ', a.wait_turn())
    a.request('turn/start', {'threadId': tid, 'effort': 'low', 'input': [
        {'type': 'text', 'text': 'List every single code word you were asked to '
         'reply with so far in this conversation, in order, comma separated, '
         'nothing else.'}]})
    print('A asks  ', a.wait_turn())
    print('A thread/read replies:', user_words(
        a.request('thread/read', {'threadId': tid, 'includeTurns': True})))
    print('A rc    ', a.close())
    fresh = run_turn(
        cwd, 'List every single code word you were asked to reply with so far in '
             'this conversation, in order, comma separated, nothing else.',
        resume=tid)
    print('fresh   ', fresh['rc'], fresh['reply'], fresh.get('error'))
    print('thread  ', tid)


if __name__ == '__main__':
    main(sys.argv[1])
