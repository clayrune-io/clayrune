import threading
import time

from flask import Flask

from mc import media, project_import_media
from mc.blueprints import media_import_routes as routes


def test_background_import_status_dedup_retry_and_deleted_project(tmp_path, monkeypatch):
    record = tmp_path / 'test_project.json'
    record.touch()
    project = {'project_path': str(tmp_path)}
    app = Flask(__name__)
    app.register_blueprint(routes.bp)
    monkeypatch.setattr(routes.projects, '_record_path', lambda pid: tmp_path / f'{pid}.json')
    monkeypatch.setattr(routes.projects, 'load_project', lambda pid: project if record.exists() else None)
    monkeypatch.setattr(routes, '_jobs', {})
    monkeypatch.setattr(media, 'MEDIA_DIR', tmp_path)
    began = threading.Event()
    release = threading.Event()

    def collect(path, cancelled):
        assert path == str(tmp_path)
        began.set()
        assert release.wait(5)
        scan = project_import_media.Collection(tmp_path)
        scan.reply('```mermaid\ngraph TD\n  A --> B\n```', {tmp_path}, 's', 100)
        return scan

    monkeypatch.setattr(project_import_media, 'collect', collect)
    url = '/api/project/test_project/media/import'
    with app.test_client() as client:
        assert client.get(url).json == {'state': 'idle'}
        first = client.post(url)
        assert first.status_code == 202
        assert began.wait(5)
        try:
            assert client.post(url).json == first.json == client.get(url).json
        finally:
            release.set()

        def wait_for_result():
            until = time.monotonic() + 5
            while time.monotonic() < until:
                state = client.get(url).json
                if state['state'] != 'running':
                    return state
                time.sleep(0.01)
            raise AssertionError('media import did not complete')

        result = wait_for_result()
        assert result['state'] == 'done'
        assert result['added'] == result['diagrams'] == 1
        assert result['files'] == result['existing'] == 0
        second = client.post(url)
        assert second.json['job_id'] != first.json['job_id']
        result = wait_for_result()
        assert result['added'] == 0 and result['existing'] == 1
        assert len(media.list_media('test_project')) == 1

        release.clear()
        began.clear()
        assert client.post(url).status_code == 202
        assert began.wait(5)
        try:
            job = routes._jobs['test_project']
            record.unlink()
            routes.forget_project('test_project')
            assert job.cancelled.is_set()
            assert client.get(url).status_code == client.post(url).status_code == 404
        finally:
            release.set()
