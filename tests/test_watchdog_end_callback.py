"""A chat the Guardian ends: its spawner is told who ended it and how long it was
silent, and a line from the middle of the work is not called its final message.

The kill, the reader's exit and the callback are the real ones; only the process
and the last step to the spawner are stand-ins.
"""
import importlib
import json
import threading
import time

import pytest

from mc.delegation_delivery import callback_payload

LINE = json.dumps({'type': 'assistant', 'message': {'role': 'assistant', 'content': [
    {'type': 'text', 'text': 'Two cases fail, I am checking them.'}]}})
HEARTBEAT = json.dumps({'type': 'tool_progress', 'heartbeat': True, 'tool_use_id': 'toolu_01',
                        'tool_name': 'Bash', 'elapsed_time_seconds': 600})


class _Proc:
    """Says its lines, then stays silent until it is killed (or ends by itself)."""
    def __init__(self, lines, pid=424242):
        self.pid, self.args, self.stdin = pid, [], None
        self.rc, self._ended, self.said = None, threading.Event(), threading.Event()
        self.stdout = self._out(lines)

    def _out(self, lines):
        for line in lines:
            yield line + '\n'
        self.said.set()
        self._ended.wait(20)

    def poll(self):
        return self.rc

    def wait(self, timeout=None):
        self._ended.wait(20)
        return self.rc

    def end(self, rc=1):
        self.rc = rc
        self._ended.set()

    kill = terminate = end


@pytest.fixture()
def run(tmp_data_dir, monkeypatch):
    server = importlib.import_module('server')
    importlib.reload(server)
    from mc.blueprints import agent_routes as ar
    sent = []
    monkeypatch.setattr(ar, '_notify_agent_spawner', lambda pid, parent, child, summary:
                        sent.append(callback_payload(child, summary, 'evt')) or True)
    monkeypatch.setattr(ar, '_proc_is_cpu_idle', lambda *a, **k: True)
    monkeypatch.setattr(ar, '_pid_is_alive', lambda pid: True)
    monkeypatch.setattr(ar, '_kill_proc_background', lambda p: p.end(1))

    def go(mode, lines, silent_s):
        """The reader hears `lines`; the Guardian looks `silent_s` later."""
        proc = _Proc(lines)
        now = time.time()
        s = {'project_id': 'p-wd', 'session_id': 'mc-wd', 'status': 'running', 'mode': mode,
             'provider': 'claude', 'proc': proc, 'process_alive': True, 'log_lines': [], 'task': 't',
             'started_at': '2026-12-21T00:00:00Z', '_notify_session': 'parent', '_delegation_turn': 1,
             'last_output_time': now, 'last_status_change_time': now}
        reader = ar._read_agent_stream_b if mode == 'B' else ar._read_agent_stream
        t = threading.Thread(target=reader, args=(proc, s), daemon=True)
        t.start()
        assert proc.said.wait(20)
        ar._guardian_check_session('mc-wd', s, s['last_output_time'] + silent_s)
        killed = proc.rc is not None
        if not killed:
            proc.end(1)
        t.join(20)
        assert not t.is_alive()
        return killed, sent, s
    return go


@pytest.mark.parametrize('mode', ['A', 'B'])
def test_the_callback_names_the_watchdog_and_the_silence(run, mode):
    killed, sent, _ = run(mode, [LINE], 1234.4)
    assert killed and len(sent) == 1
    msg = sent[0]['message']
    assert 'ended with status=error' in msg.split('\n', 1)[0]
    assert ("Clayrune's watchdog ended this chat after 1234 seconds without output. "
            "The task is not finished.") in msg
    assert 'Its final message' not in msg
    assert ('The last text it wrote before that, not a final message:\n'
            'Two cases fail, I am checking them.') in msg


@pytest.mark.parametrize('mode', ['A', 'B'])
def test_a_chat_that_fails_by_itself_is_not_put_on_the_watchdog(run, mode):
    killed, sent, s = run(mode, [LINE, HEARTBEAT], 890)
    assert not killed and '_watchdog_end' not in s
    assert len(sent) == 1 and 'watchdog' not in sent[0]['message']
    assert 'Its final message:\n' in sent[0]['message']


def test_the_note_belongs_to_the_process_that_was_ended():
    from mc import watchdog_end
    old, new = _Proc([], pid=1), _Proc([], pid=2)
    child = {'session_id': 's', 'project_id': 'p', 'task': 't', 'status': 'error', 'proc': old}
    watchdog_end.note(child, old, 950.7)
    assert '950 seconds' in callback_payload(child, 'x', 'e')['message']
    # Started again: its next end is its own. A turn that finished is finished.
    child['proc'] = new
    assert 'Its final message:\nx' in callback_payload(child, 'x', 'e')['message']
    child.update(proc=old, status='idle')
    assert 'Its final message:\nx' in callback_payload(child, 'x', 'e')['message']
