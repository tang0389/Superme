"""P8 contract fixtures: in-process create_app(data_dir, ui_dir=...), a fake built UI under the sandbox; every write stays in Superme."""
from __future__ import annotations

from contextlib import ExitStack
import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest

PROJECT = Path(__file__).resolve().parents[2].resolve()
TREE = Path(__file__).resolve().parents[2]
BASE = 'http://127.0.0.1:8766'
INDEX = b'<!doctype html><title>Superme fixture</title><div id="root"></div>\n'
ASSETS = {'assets/x.js': (b'console.log("p8");\n', {'text/javascript', 'application/javascript'}),
          'assets/x.css': (b'#root{color:red}\n', {'text/css'})}
SECRET = b'P8-SECRET-OUTSIDE-UI-DIR\n'
UNBUILT = 'Web UI is not built. Run: python3 scripts/frontend.py build'

def inside(path):
    path = Path(path).resolve()
    assert path.is_relative_to(PROJECT), 'All P8 artifacts must remain in Superme'
    return path

def pytest_configure(config):
    if config.option.basetemp is None:
        config.option.basetemp = str(TREE / 'tests/p8/.artifacts' / uuid4().hex)
    inside(config.option.basetemp)
    config.addinivalue_line('markers', 'loopback: real project-owned local TCP; needs SUPERME_P1B_LOOPBACK=1 outside the sandbox')

@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    inside(tmp_path)
    boundary = tmp_path / 'boundary'
    (boundary / 'temp').mkdir(parents=True)
    monkeypatch.setenv('SUPERME_WORKSPACE_ROOT', str(boundary))
    for key in ('TMPDIR', 'TMP', 'TEMP'):
        monkeypatch.setenv(key, str(boundary / 'temp'))
    return boundary

@pytest.fixture
def data_dir(sandbox):
    return sandbox / 'data'

@pytest.fixture
def ui_dir(sandbox):
    """A fake frontend/dist (index.html + two assets); a secret sibling one level above it must never be reachable."""
    root = sandbox / 'ui'
    (root / 'assets').mkdir(parents=True)
    (root / 'index.html').write_bytes(INDEX)
    for name, (body, _) in ASSETS.items():
        (root / name).write_bytes(body)
    (sandbox / 'secret.txt').write_bytes(SECRET)
    return root

@pytest.fixture
def app_factory():
    from superme.app import create_app
    return lambda path, **kwargs: create_app(data_dir=inside(path), **{'require_token': False, 'enable_new_clients': True, **kwargs})

@pytest.fixture
def open_client(app_factory, data_dir):
    """open_client(prepare=None, **create_app kwargs) -> started TestClient; `prepare(app)` runs before the lifespan."""
    from fastapi.testclient import TestClient
    with ExitStack() as stack:
        def enter(prepare=None, **kwargs):
            app = app_factory(data_dir, **kwargs)
            if prepare is not None:
                prepare(app)
            return stack.enter_context(TestClient(app, base_url=BASE, raise_server_exceptions=False))
        yield enter

@pytest.fixture
def client(open_client, ui_dir):
    return open_client(ui_dir=ui_dir)

def error(response, status, code):
    """The P1b error envelope: {"error": {code, message, request_id}} whose request_id echoes X-Request-ID."""
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {'error'} and set(body['error']) == {'code', 'message', 'request_id'}, body
    assert body['error']['code'] == code, body
    assert body['error']['request_id'] == response.headers['X-Request-ID'] == str(UUID(response.headers['X-Request-ID']))
    return body

def log_events(data_dir):
    files = sorted((data_dir / 'logs').glob('hub.jsonl*'))
    return [json.loads(line).get('event') for file in files for line in file.read_text(encoding='utf-8').splitlines()]
