"""Fixture for desk-v1-keep-ready.mjs: the Autopilot fixture (real Desk routes and
store in a temporary directory, nothing reaches a platform) plus three edges.

  * the model call is replaced: no engine or agent is ever started;
  * the timer does not run; POST /__draft runs one keep-ready pass in the request;
  * POST /__start starts the seeded campaign.
"""
import json
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

import werkzeug.serving
from flask import jsonify
from mc import desk
from mc import desk_keep_ready as keep_ready
from mc import desk_keep_ready_draft as draft

PROJECTS = [dict(id='alpha', name='Alpha', project_path='/isolated')]

keep_ready.engine_for = lambda project, camp: (
    {'name': 'writer', 'body': 'You write plainly.'}, SimpleNamespace(provider='claude', model=''), '')
keep_ready._spawn = lambda fn: fn()
draft._call_model = lambda provider, **kw: json.dumps(
    {'posts': [{'slot': i, 'title': f'Drafted {i}', 'body': f'Drafted post number {i}.'} for i in range(1, 11)]})

_real_make_server = werkzeug.serving.make_server


def _make_server(host, port, app, **kw):
    @app.post('/__start')
    def start():
        desk.start_campaign('camp-live')
        return jsonify({})

    @app.post('/__draft')
    def run_pass():
        keep_ready.check(lambda: PROJECTS)
        return jsonify({})

    return _real_make_server(host, port, app, **kw)


werkzeug.serving.make_server = _make_server
runpy.run_path(str(HERE / '_desk_autopilot_server.py'), run_name='__main__')
