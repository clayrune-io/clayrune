"""/api/config tells the page the largest file a chat can attach, so that a file
that is too large is named when it is picked and not after the upload."""
import pytest
from flask import Flask

from mc import state
from mc.blueprints import settings_routes


@pytest.mark.parametrize('per_file, request_cap, expected', [
    (0, None, 0),
    (0, 50 * 1024 * 1024, 50 * 1024 * 1024 - 2048),
    (1000, 50 * 1024 * 1024, 1000),
    (1000, None, 1000),
    ('x', None, 0),
    (-5, None, 0),
])
def test_config_names_the_upload_limit(monkeypatch, per_file, request_cap, expected):
    monkeypatch.setitem(state.CONFIG, 'upload_max_file_bytes', per_file)
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = request_cap
    app.register_blueprint(settings_routes.bp)
    assert app.test_client().get('/api/config').get_json()['upload_limit_bytes'] == expected
