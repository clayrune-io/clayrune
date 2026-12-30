"""Start and check the explicit media history import for a project."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from threading import Event, Lock, Thread
from uuid import uuid4

from flask import Blueprint, jsonify, request

from mc import media, project_import_media
from mc.blueprints import project_routes as projects
from mc.core import _log
from mc.project_deletion import canonical_id

bp = Blueprint('media_import', __name__)


@dataclass
class Job:
    id: str = field(default_factory=lambda: uuid4().hex)
    cancelled: Event = field(default_factory=Event)
    result: dict = field(default_factory=lambda: {'state': 'running'})

    def response(self) -> dict:
        return {'job_id': self.id, **self.result}


_jobs: dict[str, Job] = {}
_lock = Lock()


def forget_project(project_id: str) -> None:
    """Stop an in-flight scan from publishing rows after its project is deleted."""
    with _lock:
        job = _jobs.pop(project_id, None)
        if job is not None:
            job.cancelled.set()


def _run(project_id: str, path: str, job: Job) -> None:
    try:
        scan = project_import_media.collect(path, job.cancelled.is_set)
        rows = project_import_media.prepare(scan, project_id, media.MEDIA_DIR, job.cancelled.is_set)
        with projects._project_write_lock(project_id):
            if job.cancelled.is_set():
                return
            current = projects.load_project(project_id)
            if not current or current.get('project_path') != path:
                raise ValueError('The project folder changed during the import.')
            added = media.add_imported(project_id, rows)
        result = {
            'state': 'done', 'added': len(added), 'files': sum('path' in row for row in added),
            'diagrams': sum(row['kind'] == 'diagram' for row in added),
            'by_kind': dict(Counter(row['kind'] for row in added)),
            'existing': len(rows) - len(added), 'chats': dict(scan.chats),
            'skipped': dict(scan.skipped),
        }
    except ValueError as exc:
        result = {'state': 'failed', 'error': str(exc)}
    except Exception as exc:
        _log(f'[media-import] failed for {project_id}: {exc}', flush=True)
        result = {'state': 'failed', 'error': 'Could not import media from earlier chats.'}
    with _lock:
        job.result = result


@bp.route('/api/project/<project_id>/media/import', methods=['GET', 'POST'])
def media_import_route(project_id):
    record = projects._record_path(project_id)
    if record is None or not record.is_file():
        return jsonify({'error': 'Project not found.'}), 404
    project_id = canonical_id(record)
    with projects._project_write_lock(project_id), _lock:
        project = projects.load_project(project_id)
        if project is None:
            return jsonify({'error': 'Project not found.'}), 404
        job = _jobs.get(project_id)
        if request.method == 'GET':
            return jsonify(job.response() if job else {'state': 'idle'})
        if job and job.result['state'] == 'running':
            return jsonify(job.response()), 202
        path = project.get('project_path')
        if not path or project_id == '_incognito':
            return jsonify({'error': 'Choose a project with a local folder.'}), 400
        job = Job()
        _jobs[project_id] = job
        try:
            Thread(target=_run, args=(project_id, path, job),
                   name='media-import', daemon=True).start()
        except RuntimeError as exc:
            _log(f'[media-import] could not start for {project_id}: {exc}', flush=True)
            job.result = {'state': 'failed', 'error': 'Could not start the media import.'}
            return jsonify(job.response()), 503
        return jsonify(job.response()), 202
